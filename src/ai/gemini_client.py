"""
Google Gemini AI Client
High-performance, free-tier friendly AI client with 15 RPM, 1M tokens/day
Supports automatic API key rotation on rate limit errors
"""
import asyncio
import json
import time
from typing import Dict, List, Optional, Any
import google.generativeai as genai
from google.api_core import exceptions as google_exceptions

from src.utils.config import get_settings
from src.utils.logger import get_logger

logger = get_logger(__name__)


class GeminiClient:
    """
    Google Gemini API client for context-aware command processing
    Optimized for structured JSON responses with function calling
    Supports automatic API key rotation on rate limit errors
    """
    
    def __init__(self):
        self.settings = get_settings()
        
        # Collect all available API keys (primary + numbered)
        self.api_keys: List[str] = []
        
        # Add primary API key first (if set)
        if self.settings.gemini.api_key:
            self.api_keys.append(self.settings.gemini.api_key)
        
        # Add numbered API keys (for rotation) only when multiple keys are enabled
        if self.settings.gemini.multi_key:
            for extra in (
                self.settings.gemini.api_key_1,
                self.settings.gemini.api_key_2,
                self.settings.gemini.api_key_3,
            ):
                if extra:
                    self.api_keys.append(extra)
        
        # The same key is often listed twice (GEMINI_API_KEY and GEMINI_API_KEY_1): rotate through distinct keys only.
        self.api_keys = list(dict.fromkeys(k for k in self.api_keys if k))

        if not self.api_keys:
            raise ValueError("No Gemini API keys configured (GEMINI_API_KEY or GEMINI_API_KEY_1/2/3)")
        
        # Track current API key index (will be loaded from Redis if available)
        self.current_key_index = 0
        self.key_rotated = False  # Track if we've rotated keys in this session
        self.initial_key_index = 0  # Track the key we started with
        
        # Initialize with first key (will be updated if Redis has a saved working key)
        self._configure_client()
        
        logger.info(f"Gemini client initialized with model: {self.settings.gemini.model}, {len(self.api_keys)} API key(s) available")
    
    async def initialize(self):
        """Async initialization to load working key from Redis"""
        # Always start on the FIRST key (the paid one; it also keeps the implicit prompt cache warm).
        # A secondary key is only a fallback while the first is failing, so a previously saved
        # "working key" index is deliberately ignored.
        working_index = None
        if working_index is not None:
            self.current_key_index = working_index
            self.initial_key_index = working_index
            self._configure_client()
            logger.info(f"Using saved working API key: {self.current_key_index + 1}")
    
    def _configure_client(self):
        """Configure genai with current API key and recreate models"""
        current_key = self.api_keys[self.current_key_index]
        transport = (getattr(self.settings.gemini, "transport", "") or "").strip().lower()
        if transport:
            genai.configure(api_key=current_key, transport=transport)
        else:
            genai.configure(api_key=current_key)
        
        # Reinitialize models with current API key
        self.model_json = genai.GenerativeModel(
            model_name=self.settings.gemini.model,
            generation_config={
                "temperature": self.settings.gemini.temperature,
                "max_output_tokens": self.settings.gemini.max_tokens,
                "response_mime_type": "application/json",
                "top_p": 0.95,  # Faster, more focused responses
                "top_k": 40,
            }
        )
        self.model_text = genai.GenerativeModel(
            model_name=self.settings.gemini.model,
            generation_config={
                "temperature": self.settings.gemini.temperature,
                "max_output_tokens": self.settings.gemini.max_tokens,
                "top_p": 0.95,
                "top_k": 40,
            }
        )
    
    def _is_rate_limit_error(self, error: Exception) -> bool:
        """Check if error is a rate limit/quota error"""
        error_str = str(error).lower()
        
        # Check for ResourceExhausted (rate limit) or InvalidArgument (bad key)
        if isinstance(error, (google_exceptions.ResourceExhausted, google_exceptions.InvalidArgument)):
            return True
            
        # Check error message for rate limit indicators OR invalid key indicators
        rate_limit_indicators = [
            "resource exhausted",
            "rate limit",
            "quota exceeded",
            "quota limit",
            "429",
            "too many requests",
            "api key not valid",
            "api key expired",
            "api_key_invalid",
            # A revoked/leaked/forbidden key is a KEY problem: rotate to the next key instead of failing.
            "reported as leaked",
            "api key was reported",
            "permission_denied",
            "permission denied",
            "403",
            "400"
        ]
        
        return any(indicator in error_str for indicator in rate_limit_indicators)

    def _is_timeout_error(self, error: Exception) -> bool:
        """Check if error is a request timeout / deadline exceeded error."""
        if isinstance(error, (asyncio.TimeoutError, TimeoutError, google_exceptions.DeadlineExceeded)):
            return True
        error_str = str(error).lower()
        return any(token in error_str for token in ("deadline exceeded", "timed out", "timeout"))
    
    PRIMARY_RETRY_SECONDS = 300

    def _return_to_primary_if_due(self) -> None:
        """After a fallback rotation, try the first (primary) key again after a cool-down."""
        if self.current_key_index != 0 and time.time() - getattr(self, "_rotated_at", 0.0) > self.PRIMARY_RETRY_SECONDS:
            self.current_key_index = 0
            self._configure_client()
            logger.info("Gemini: back on the primary API key")

    def _rotate_api_key(self) -> bool:
        """Rotate to next available API key"""
        if len(self.api_keys) <= 1:
            logger.warning("Only one API key available, cannot rotate")
            return False
        
        self.current_key_index = (self.current_key_index + 1) % len(self.api_keys)
        self._configure_client()
        self.key_rotated = True
        self._rotated_at = time.time()
        
        logger.info(f"Rotated to API key {self.current_key_index + 1} of {len(self.api_keys)}")
        return True
    
    async def _load_working_key_index(self) -> Optional[int]:
        """Load the last working API key index from Redis"""
        try:
            from src.database.redis_client import get_redis_client
            redis = await get_redis_client()
            saved_index = await redis.get("gemini:working_key_index")
            if saved_index:
                index = int(saved_index)
                if 0 <= index < len(self.api_keys):
                    logger.info(f"Loaded working API key index from Redis: {index + 1}")
                    return index
        except Exception as e:
            logger.debug(f"Could not load working key index from Redis: {e}")
        return None
    
    async def _save_working_key_index(self, index: int):
        """Deliberately a no-op: the primary key is always preferred (see initialize())."""
        return

    async def chat(self, messages: List[Dict[str, str]], use_json_format: bool = True) -> Optional[Dict[str, Any]]:
        """
        Send chat request to Gemini API with context awareness
        Automatically rotates API keys on rate limit errors
        
        Args:
            messages: List of message dicts with 'role' and 'content'
                     Format: [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]
        
        Returns:
            Parsed JSON response with intent, commands, and response text
        """
        self._return_to_primary_if_due()
        # Track if we've rotated for this request
        rotated_this_request = False
        max_key_attempts = max(1, len(self.api_keys))
        raw_timeout = getattr(self.settings.gemini, "timeout", 20.0)
        try:
            timeout = float(raw_timeout)
        except (TypeError, ValueError):
            timeout = 20.0
        if timeout <= 0:
            timeout = 20.0
        raw_timeout_retries = getattr(self.settings.gemini, "timeout_retries", 1)
        try:
            max_timeout_retries = max(0, int(raw_timeout_retries))
        except (TypeError, ValueError):
            max_timeout_retries = 1

        system_prompts = []
        conversation = []

        for msg in messages:
            if msg["role"] == "system":
                system_prompts.append(msg["content"])
            elif msg["role"] == "user":
                conversation.append({"role": "user", "parts": [msg["content"]]})
            elif msg["role"] == "assistant":
                conversation.append({"role": "model", "parts": [msg["content"]]})

        if not conversation:
            logger.error("No user messages found in conversation")
            return None

        user_message = conversation[-1]["parts"][0]
        full_system_prompt = "\n\n".join(system_prompts)

        history_text = ""
        if len(conversation) > 1:
            history_text = "Conversation History:\n"
            for msg in conversation[:-1]:
                prefix = "User" if msg["role"] == "user" else "Assistant"
                history_text += f"{prefix}: {msg['parts'][0]}\n"
            history_text += "\n"

        if use_json_format:
            full_prompt = f"{full_system_prompt}\n\n{history_text}User: {user_message}\n\nRespond with valid JSON only."
        else:
            full_prompt = f"{full_system_prompt}\n\n{history_text}User: {user_message}"

        key_attempts = 0
        timeout_attempts = 0
        total_attempts = 0

        while key_attempts < max_key_attempts:
            total_attempts += 1
            try:
                logger.debug(f"Sending request to Gemini API (key {self.current_key_index + 1}/{len(self.api_keys)}): {user_message[:100]}...")

                # Generate response - use appropriate model based on format
                model = self.model_json if use_json_format else self.model_text

                request_started_at = time.perf_counter()
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        model.generate_content,
                        full_prompt,
                        request_options={"timeout": timeout},
                    ),
                    timeout=timeout + 2.0,
                )
                logger.info("[TIMING] Gemini generation: %.0f ms | model=%s attempt=%d",
                            (time.perf_counter() - request_started_at) * 1000,
                            self.settings.gemini.model, total_attempts)

                # If not using JSON format, return plain text wrapped in expected dict format
                if not use_json_format:
                    result = {
                        "response": response.text.strip(),
                        "intent": "summary",
                        "commands": [],
                        "is_followup": False,
                        "update_context": False
                    }
                else:
                    result = self._parse_json_response(response.text)

                if result and (rotated_this_request or self.current_key_index != self.initial_key_index):
                    # Save the working key index to Redis as the new default
                    await self._save_working_key_index(self.current_key_index)

                if result:
                    logger.info(f"Gemini response: intent={result.get('intent')}, commands={len(result.get('commands', []))}")
                    return result
                else:
                    logger.error("Failed to parse Gemini response")
                    return None

            except Exception as e:
                # Check if this is a timeout error (bounded retries; rebuild client to drop stale connections)
                if self._is_timeout_error(e):
                    if timeout_attempts < max_timeout_retries:
                        timeout_attempts += 1
                        logger.warning(
                            "Gemini request timed out after %.1fs (retry %d/%d); reconfiguring client and retrying",
                            timeout, timeout_attempts, max_timeout_retries,
                        )
                        self._configure_client()
                        continue
                    logger.error(
                        "Gemini request timed out after %.1fs (%d retry attempt(s) exhausted): %s",
                        timeout, timeout_attempts, e,
                    )
                    return None

                # Check if this is a rate limit error
                if self._is_rate_limit_error(e):
                    key_attempts += 1
                    logger.warning(f"Rate limit error detected (attempt {key_attempts}/{max_key_attempts}): {e}")

                    if key_attempts < max_key_attempts and self._rotate_api_key():
                        rotated_this_request = True
                        logger.info(f"Retrying with new API key (key {self.current_key_index + 1})")
                        continue  # Retry with new key
                    else:
                        logger.error("Cannot rotate API key, all keys may be exhausted")
                        return None
                else:
                    # Not a rate limit or timeout error, log and return
                    logger.error(f"Error in Gemini chat (non-rate-limit): {e}", exc_info=True)
                    return None

        # If we exhausted all retries
        logger.error(f"Failed after {max_key_attempts} attempts with all available API keys")
        return None
    
    def _parse_json_response(self, response_text: str) -> Optional[Dict[str, Any]]:
        """Parse JSON response from Gemini — robust against common model quirks.

        Handles:
        - Markdown code fences (```json ... ```)
        - JSON arrays wrapping a single object  ([{...}])
        - JSON blob embedded inside surrounding prose
        - Missing fields (filled with safe defaults)
        """
        if not response_text:
            logger.error("Gemini returned an empty response body")
            return None

        def _extract_dict(text: str) -> Optional[Dict[str, Any]]:
            """Try to parse text as JSON and return the first dict found."""
            text = text.strip()
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return None

            if isinstance(parsed, dict):
                return parsed
            # Gemini sometimes wraps its response in a list
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        logger.debug("Gemini returned a JSON array — using first dict element")
                        return item
            logger.error(f"Parsed JSON is neither dict nor list-of-dicts: {type(parsed)}")
            return None

        # ── Strategy 1: strip markdown fences then parse ──────────────────────
        text = response_text.strip()
        if text.startswith("```"):
            # Remove opening fence (```json or just ```)
            text = text.split("\n", 1)[-1]
        if text.endswith("```"):
            text = text.rsplit("```", 1)[0]
        text = text.strip()

        parsed = _extract_dict(text)

        # ── Strategy 2: find the first {...} block in the raw text ────────────
        if parsed is None:
            import re
            # Find the outermost { ... } in the response
            match = re.search(r'\{.*\}', response_text, re.DOTALL)
            if match:
                logger.debug("Extracting embedded JSON object from Gemini prose response")
                parsed = _extract_dict(match.group(0))

        # ── Strategy 3: find the first [...] block ────────────────────────────
        if parsed is None:
            import re
            match = re.search(r'\[.*\]', response_text, re.DOTALL)
            if match:
                logger.debug("Extracting embedded JSON array from Gemini prose response")
                parsed = _extract_dict(match.group(0))

        if parsed is None:
            logger.error("Failed to parse Gemini response as JSON after all strategies")
            logger.error(f"Raw Gemini response (first 800 chars): {response_text[:800]}")
            return None

        # ── Normalise to expected schema ──────────────────────────────────────
        return {
            "intent":            parsed.get("intent", "unknown"),
            "commands":          parsed.get("commands", []),
            "response":          parsed.get("response", "Done"),
            "update_context":    parsed.get("update_context", True),
            "expecting_followup": parsed.get("expecting_followup", False),
            "needs_context":     parsed.get("needs_context", []),
            # Short mood phrase for expressive TTS; sanitised by the assistant.
            "tone":              parsed.get("tone") if isinstance(parsed.get("tone"), str) else None,
        }


_gemini_client: Optional[GeminiClient] = None


async def get_gemini_client() -> GeminiClient:
    """Get or create global Gemini client"""
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = GeminiClient()
        # Load working key from Redis if available
        await _gemini_client.initialize()
    return _gemini_client


async def close_gemini_client():
    """Close global Gemini client"""
    global _gemini_client
    if _gemini_client:
        _gemini_client = None
