"""
Redis Client for Context Management and Caching
Handles conversation context, app paths cache, LLM response cache, and TTS audio cache
"""
import asyncio
import json
import hashlib
import time
from typing import Optional, Dict, Any
from redis import asyncio as aioredis
from redis import exceptions as redis_exceptions

from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)


# Failures that mean "Redis cannot be reached right now" (as opposed to a bad command).
_NETWORK_ERRORS = (
    redis_exceptions.ConnectionError,
    redis_exceptions.TimeoutError,
    ConnectionError,
    TimeoutError,
    asyncio.TimeoutError,
    OSError,
)
_RECOVERY_CHECK_SECONDS = 20


class _MemoryStore:
    """The few Redis calls Aiden uses, kept in this process, for while the real Redis cannot be reached.

    Shared by every event loop. It is bounded, and keys expire like they do in Redis.
    """

    def __init__(self, max_entries: int = 512):
        self._data: Dict[Any, tuple] = {}
        self._max = max_entries

    def _live(self, key):
        entry = self._data.get(key)
        if entry is None:
            return None
        if entry[1] is not None and entry[1] <= time.monotonic():
            self._data.pop(key, None)
            return None
        return entry

    def _put(self, key, value, ttl):
        self._data.pop(key, None)
        self._data[key] = (value, time.monotonic() + ttl if ttl else None)
        while len(self._data) > self._max:
            self._data.pop(next(iter(self._data)))

    async def ping(self):
        return True

    async def get(self, key):
        entry = self._live(key)
        return entry[0] if entry else None

    async def set(self, key, value, ex=None, **_):
        self._put(key, value, ex)
        return True

    async def setex(self, key, ttl, value):
        self._put(key, value, ttl)
        return True

    async def delete(self, *keys):
        return sum(1 for key in keys if self._data.pop(key, None) is not None)

    async def expire(self, key, ttl):
        entry = self._live(key)
        if not entry:
            return False
        self._put(key, entry[0], ttl)
        return True

    async def flushdb(self):
        self._data.clear()
        return True

    async def dbsize(self):
        return sum(1 for key in list(self._data) if self._live(key))

    async def info(self, *_):
        return {}

    async def scan_iter(self, match=None, count=None):
        import fnmatch

        for key in list(self._data):
            if self._live(key) and (match is None or fnmatch.fnmatch(str(key), match)):
                yield key

    async def close(self):
        return None

    aclose = close


_memory_text = _MemoryStore()
_memory_binary = _MemoryStore(max_entries=128)


class _GuardedRedis:
    """A Redis connection that never makes Aiden wait on a dead network.

    Calls go to the real Redis. If one fails because Redis cannot be reached, the owner trips a breaker: from
    then on every call is answered from the local store at once (no 5 second stall per call) until a
    background check sees Redis answer again.
    """

    def __init__(self, owner, real, memory):
        self._owner, self._real, self._memory = owner, real, memory

    def __getattr__(self, name):
        if name in ("close", "aclose"):
            return getattr(self._real, name)

        async def call(*args, **kwargs):
            if self._owner.degraded:
                return await getattr(self._memory, name)(*args, **kwargs)
            try:
                return await getattr(self._real, name)(*args, **kwargs)
            except _NETWORK_ERRORS as exc:
                self._owner._trip(exc)
                return await getattr(self._memory, name)(*args, **kwargs)

        return call

    async def scan_iter(self, *args, **kwargs):
        source = self._memory if self._owner.degraded else self._real
        try:
            async for key in source.scan_iter(*args, **kwargs):
                yield key
        except _NETWORK_ERRORS as exc:
            self._owner._trip(exc)


class RedisClient:
    """Async Redis client for caching and context management"""
    
    def __init__(self):
        self.settings = get_settings()
        self.client: Optional[aioredis.Redis] = None
        self.binary_client: Optional[aioredis.Redis] = None  # For binary data like audio
        self.degraded = False  # True while Redis cannot be reached and the local store answers instead
        self._recover_task: Optional[asyncio.Task] = None
        self._real_client = None
        
    async def connect(self):
        """Initialize the Redis connection. An unreachable Redis is not fatal: Aiden carries on on a local store."""
        real_text = await aioredis.from_url(
            self.settings.redis.url,
            decode_responses=True,  # Decode text responses
            socket_timeout=self.settings.redis.socket_timeout,
            socket_connect_timeout=self.settings.redis.socket_connect_timeout,
            socket_keepalive=True,  # a hosted Redis closes idle connections; keep them alive
            health_check_interval=30,  # and test one before it is used after a quiet spell
            retry_on_timeout=True,
        )
        real_binary = await aioredis.from_url(
            self.settings.redis.url,
            decode_responses=False,  # Keep binary data as bytes
            socket_timeout=self.settings.redis.socket_timeout,
            socket_connect_timeout=self.settings.redis.socket_connect_timeout,
            socket_keepalive=True,
            health_check_interval=30,
            retry_on_timeout=True,
        )
        self._real_client = real_text
        self.client = _GuardedRedis(self, real_text, _memory_text)
        self.binary_client = _GuardedRedis(self, real_binary, _memory_binary)
        try:
            await real_text.ping()
            logger.info("Connected to Redis successfully")
        except _NETWORK_ERRORS as exc:
            self._trip(exc)

    def _trip(self, exc: BaseException):
        """Redis cannot be reached: answer from the local store and check in the background until it is back."""
        if self.degraded:
            return
        self.degraded = True
        logger.warning("Redis unreachable (%s); using the local cache until it is back", exc)
        try:
            self._recover_task = asyncio.get_running_loop().create_task(self._recover())
        except RuntimeError:
            self.degraded = False  # no running loop to check from; the next call will try the real Redis

    async def _recover(self):
        try:
            while self.degraded:
                await asyncio.sleep(_RECOVERY_CHECK_SECONDS)
                try:
                    await asyncio.wait_for(self._real_client.ping(), timeout=3)
                except Exception:
                    continue
                self.degraded = False
                logger.info("Redis is reachable again; back to the shared cache")
        except asyncio.CancelledError:
            raise

    async def disconnect(self):
        """Close Redis connection"""
        if self._recover_task:
            self._recover_task.cancel()
        if self.client:
            await self.client.close()
        if self.binary_client:
            await self.binary_client.close()
        logger.info("Disconnected from Redis")
    
    
    async def save_context(
        self,
        conversation_id: str,
        context: Dict[str, Any],
        ttl: Optional[int] = None
    ):
        """
        Save conversation context to Redis
        
        Args:
            conversation_id: Unique conversation ID
            context: Context dictionary containing history, entities, etc.
            ttl: Time to live in seconds (default from config)
        """
        if not self.settings.cache.enable_caching:
            return
        
        try:
            key = f"conversation_context:{conversation_id}"
            ttl = ttl or self.settings.cache.ttl_context
            
            await self.client.setex(
                key,
                ttl,
                json.dumps(context, default=str)
            )
            logger.debug(f"Saved context for conversation {conversation_id}")
            
        except Exception as e:
            # Ignore event loop errors - they're non-critical
            if "attached to a different loop" not in str(e):
                logger.error(f"Error saving context: {e}")
    
    async def get_context(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        """
        Get conversation context from Redis
        
        Args:
            conversation_id: Unique conversation ID
            
        Returns:
            Context dictionary or None if not found
        """
        if not self.settings.cache.enable_caching:
            return None
        
        try:
            key = f"conversation_context:{conversation_id}"
            data = await self.client.get(key)
            
            if data:
                return json.loads(data)
            return None
            
        except Exception as e:
            logger.error(f"Error getting context: {e}")
            return None
    
    async def delete_context(self, conversation_id: str):
        """Delete conversation context"""
        try:
            key = f"conversation_context:{conversation_id}"
            await self.client.delete(key)
            logger.debug(f"Deleted context for conversation {conversation_id}")
        except Exception as e:
            logger.error(f"Error deleting context: {e}")
    
    async def extend_context_ttl(self, conversation_id: str, ttl: Optional[int] = None):
        """Extend TTL for conversation context"""
        try:
            key = f"conversation_context:{conversation_id}"
            ttl = ttl or self.settings.cache.ttl_context
            await self.client.expire(key, ttl)
        except Exception as e:
            logger.error(f"Error extending context TTL: {e}")
    
    
    async def cache_app_path(self, app_name: str, app_path: str):
        """Cache application executable path"""
        if not self.settings.cache.enable_caching:
            return
        
        try:
            key = f"app_path:{app_name.lower()}"
            ttl = self.settings.cache.ttl_app_paths
            
            await self.client.setex(key, ttl, app_path)
            logger.debug(f"Cached path for {app_name}: {app_path}")
            
        except Exception as e:
            logger.error(f"Error caching app path: {e}")
    
    async def get_app_path(self, app_name: str) -> Optional[str]:
        """Get cached application path"""
        if not self.settings.cache.enable_caching:
            return None
        
        try:
            key = f"app_path:{app_name.lower()}"
            path = await self.client.get(key)
            
            if path:
                logger.debug(f"Cache hit for app {app_name}: {path}")
            return path
            
        except Exception as e:
            logger.error(f"Error getting app path: {e}")
            return None
    
    async def clear_app_cache(self):
        """Clear all cached app paths"""
        try:
            pattern = "app_path:*"
            keys = []
            async for key in self.client.scan_iter(match=pattern):
                keys.append(key)
            
            if keys:
                await self.client.delete(*keys)
                logger.info(f"Cleared {len(keys)} app paths from cache")
                
        except Exception as e:
            logger.error(f"Error clearing app cache: {e}")
    
    
    async def cache_llm_response(
        self,
        query: str,
        context_hash: str,
        response: Dict[str, Any]
    ):
        """
        Cache LLM response for identical queries with same context
        
        Args:
            query: User query
            context_hash: Hash of context to ensure same context
            response: LLM response dictionary
        """
        if not self.settings.cache.enable_caching:
            return
        
        try:
            # Create cache key from query + context hash
            cache_input = f"{query}:{context_hash}"
            cache_key = hashlib.md5(cache_input.encode()).hexdigest()
            key = f"llm_response:{cache_key}"
            ttl = self.settings.cache.ttl_llm_response
            
            await self.client.setex(
                key,
                ttl,
                json.dumps(response, default=str)
            )
            logger.debug(f"Cached LLM response for query: {query[:50]}...")
            
        except Exception as e:
            logger.error(f"Error caching LLM response: {e}")
    
    async def get_llm_response(
        self,
        query: str,
        context_hash: str
    ) -> Optional[Dict[str, Any]]:
        """Get cached LLM response"""
        if not self.settings.cache.enable_caching:
            return None
        
        try:
            cache_input = f"{query}:{context_hash}"
            cache_key = hashlib.md5(cache_input.encode()).hexdigest()
            key = f"llm_response:{cache_key}"
            
            data = await self.client.get(key)
            if data:
                logger.debug(f"Cache hit for LLM query: {query[:50]}...")
                return json.loads(data)
            return None
            
        except Exception as e:
            logger.error(f"Error getting LLM response: {e}")
            return None
    
    
    async def cache_tts_audio(self, text: str, audio_data: bytes):
        """Cache TTS generated audio"""
        if not self.settings.cache.enable_caching:
            return
        
        try:
            text_hash = hashlib.md5(text.encode()).hexdigest()
            key = f"tts_audio:{text_hash}"
            ttl = self.settings.cache.ttl_tts_audio
            
            await self.binary_client.setex(key, ttl, audio_data)
            logger.debug(f"Cached TTS audio for text: {text[:50]}...")
            
        except Exception as e:
            # Don't log as error - this is expected when event loops change
            logger.debug(f"TTS cache write unavailable: {e}")
    
    async def get_tts_audio(self, text: str) -> Optional[bytes]:
        """Get cached TTS audio"""
        if not self.settings.cache.enable_caching:
            return None
        
        try:
            text_hash = hashlib.md5(text.encode()).hexdigest()
            key = f"tts_audio:{text_hash}"
            
            audio_data = await self.binary_client.get(key)
            if audio_data:
                logger.debug(f"Cache hit for TTS text: {text[:50]}...")
                return audio_data
            return None
            
        except Exception as e:
            # Don't log as error - this is expected when event loops change
            logger.debug(f"TTS cache unavailable: {e}")
            return None
    
    
    async def set(self, key: str, value: Any, ttl: Optional[int] = None):
        """Set generic cache value"""
        try:
            if ttl:
                await self.client.setex(key, ttl, value)
            else:
                await self.client.set(key, value)
        except Exception as e:
            logger.error(f"Error setting cache key {key}: {e}")
    
    async def get(self, key: str) -> Optional[Any]:
        """Get generic cache value"""
        try:
            return await self.client.get(key)
        except Exception as e:
            logger.error(f"Error getting cache key {key}: {e}")
            return None
    
    async def delete(self, key: str):
        """Delete cache key"""
        try:
            await self.client.delete(key)
        except Exception as e:
            logger.error(f"Error deleting cache key {key}: {e}")
    
    async def clear_all(self):
        """Clear all cache (use with caution!)"""
        try:
            await self.client.flushdb()
            logger.warning("Cleared all Redis cache")
        except Exception as e:
            logger.error(f"Error clearing cache: {e}")
    
    async def get_stats(self) -> Dict[str, Any]:
        """Get cache statistics"""
        try:
            info = await self.client.info()
            return {
                "used_memory": info.get("used_memory_human"),
                "connected_clients": info.get("connected_clients"),
                "total_keys": await self.client.dbsize(),
                "hits": info.get("keyspace_hits", 0),
                "misses": info.get("keyspace_misses", 0),
                "hit_rate": (
                    info.get("keyspace_hits", 0) / 
                    max(info.get("keyspace_hits", 0) + info.get("keyspace_misses", 0), 1)
                ) * 100
            }
        except Exception as e:
            # Ignore event loop errors - they're non-critical
            if "attached to a different loop" not in str(e):
                logger.error(f"Error getting cache stats: {e}")
            return {}


import asyncio
import threading
_redis_clients: Dict[int, RedisClient] = {}
_client_lock = threading.Lock()


async def get_redis_client() -> RedisClient:
    """Get or create Redis client for current event loop without deadlocking."""
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
        
        # Fast path without lock
        with _client_lock:
            if loop_id in _redis_clients:
                return _redis_clients[loop_id]
        
        # Client not found, create it OUTSIDE the lock to prevent deadlocks
        # if connect() yields to the event loop.
        client = RedisClient()
        await client.connect()
        
        with _client_lock:
            # Check if another task created it while we were connecting
            if loop_id in _redis_clients:
                # Another task beat us to it; close ours and return theirs
                asyncio.create_task(client.disconnect())
                return _redis_clients[loop_id]
            else:
                _redis_clients[loop_id] = client
                logger.debug(f"Created Redis client for event loop {loop_id}")
                return client
                
    except Exception as e:
        logger.error(f"Error getting Redis client: {e}", exc_info=True)
        # Fallback: create an unmanaged client so the app doesn't crash
        try:
            logger.warning("Creating fallback unmanaged Redis client due to error")
            client = RedisClient()
            await client.connect()
            return client
        except Exception as fallback_error:
            logger.critical(f"Failed to create fallback Redis client: {fallback_error}")
            raise RuntimeError(f"Redis client unavailable: {fallback_error}") from fallback_error


async def close_redis_client():
    """Close Redis client for current event loop"""
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
        
        with _client_lock:
            client = _redis_clients.pop(loop_id, None)
        # Never await while holding a thread lock: another coroutine may
        # need the registry before the disconnect can complete.
        if client is not None:
            await client.disconnect()
            logger.debug(f"Closed Redis client for event loop {loop_id}")
    
    except Exception as e:
        logger.debug(f"Error closing Redis client: {e}")


async def close_all_redis_clients():
    """Close all Redis clients (for shutdown)"""
    with _client_lock:
        clients = list(_redis_clients.items())
        _redis_clients.clear()
    for loop_id, client in clients:
        try:
            await client.disconnect()
            logger.debug(f"Closed Redis client for event loop {loop_id}")
        except Exception as e:
            logger.debug(f"Error closing client {loop_id}: {e}")
