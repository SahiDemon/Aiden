import { useState, useEffect, useRef, useCallback } from 'react'
import {
  applyBackendOrigin,
  backendHttpOrigin,
  backendWsOrigin,
  ensureBackendOrigin,
  isBackendOriginReady,
  isDesktopApp,
  onDesktopEvent,
} from '../lib/desktop'

const getWsUrl = () => `${backendWsOrigin()}/api/v1/ws`

const withExpiry = item => ({ ...item, expiresAt: Date.now() + (item.ttl || 0) * 1000 })

export const useWebSocket = (url) => {
  const hasExplicitUrl = typeof url === 'string' && url.length > 0
  const [activeUrl, setActiveUrl] = useState(() => {
    if (hasExplicitUrl) return url
    if (isDesktopApp() && !isBackendOriginReady()) return null
    return getWsUrl()
  })
  const [reconnectSeq, setReconnectSeq] = useState(0)
  const [connected, setConnected] = useState(false)
  const [messages, setMessages] = useState([])
  const [voiceActivity, setVoiceActivity] = useState({ status: 'idle', speaking: false })
  const [systemMetrics, setSystemMetrics] = useState(null)
  const [deviceUpdates, setDeviceUpdates] = useState(null)
  const [speakingText, setSpeakingText] = useState('')
  const [timerUpdates, setTimerUpdates] = useState(null)
  const [timerStates, setTimerStates] = useState({})
  const [boosterUpdate, setBoosterUpdate] = useState(null)
  const [confirmations, setConfirmations] = useState([])
  const [audioBlocked, setAudioBlocked] = useState(false)
  const [audioEnabled, setAudioEnabled] = useState(() => !isDesktopApp())
  const [audioError, setAudioError] = useState('')
  const audioEnabledRef = useRef(!isDesktopApp())
  const playerRef = useRef(null)
  const audioRef = useRef(null)
  const audioQueueRef = useRef([])

  // Reuse the element enabled by the microphone's user gesture, including on Safari.
  const unlockAudio = useCallback(() => {
    if (isDesktopApp() || !audioEnabledRef.current) return
    if (audioRef.current) { audioRef.current.play().catch(() => setAudioBlocked(true)); return }
    if (playerRef.current) return
    const audio = new Audio('data:audio/wav;base64,UklGRsQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YaAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA')
    playerRef.current = audio
    audio.play().catch(() => {
      if (!audioRef.current && playerRef.current === audio) playerRef.current = null
    })
  }, [])

  const playNextAudio = useCallback(() => {
    if (audioRef.current || !audioEnabledRef.current) return
    const item = audioQueueRef.current.shift()
    if (!item) return
    const audio = playerRef.current || new Audio()
    playerRef.current = audio
    audio.src = item.audio_uri
    audio.playbackItem = item
    setAudioError('')
    setSpeakingText(item.text || '')
    const report = state => {
      if (item.source === 'web' && item.speech_id && wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'tts_playback', data: {
          speech_id: item.speech_id, state, position: audio.currentTime || 0,
        } }))
      }
    }
    let clock = null
    const stopClock = () => { if (clock !== null) { clearInterval(clock); clock = null } }
    audio.reportEnd = () => { stopClock(); report('ended') }
    audio.onpause = () => {
      stopClock()
      if (audioRef.current === audio && audio.playbackItem === item) {
        report('blocked')
        setAudioBlocked(true)
        setVoiceActivity(prev => ({ ...prev, status: 'idle', speaking: false }))
      }
    }
    audio.ontimeupdate = () => report('progress')
    audioRef.current = audio
    audio.onplaying = () => {
      if (audioRef.current !== audio || audio.playbackItem !== item) return
      report('playing')
      stopClock()
      if (item.source === 'web' && item.speech_id) clock = setInterval(() => report('progress'), 50)
      setAudioBlocked(false)
      setVoiceActivity(prev => ({ ...prev, status: 'speaking', speaking: true }))
    }
    const finish = () => {
      if (audioRef.current !== audio || audio.playbackItem !== item) return
      stopClock()
      report('ended')
      audioRef.current = null
      setAudioBlocked(false)
      setVoiceActivity(prev => ({ ...prev, status: 'idle', speaking: false }))
      playNextAudio()
    }
    audio.onended = finish
    const fail = () => {
      if (audioRef.current !== audio || audio.playbackItem !== item) return
      finish()
      setAudioError('Could not play the voice reply on this device. Try another voice request or check your browser’s audio settings.')
    }
    audio.onerror = fail
    audio.play().catch(error => {
      if (audioRef.current !== audio || audio.playbackItem !== item) return
      if (error.name !== 'NotAllowedError') { fail(); return }
      report('blocked')
      setAudioBlocked(true)
      setVoiceActivity(prev => ({ ...prev, status: 'idle', speaking: false }))
    })
  }, [])
  const resumeAudio = useCallback(() => {
    audioRef.current?.play().then(() => setAudioBlocked(false)).catch(() => setAudioBlocked(true))
  }, [])
  const toggleAudio = useCallback(() => {
    const enabled = !audioEnabledRef.current
    audioEnabledRef.current = enabled
    setAudioEnabled(enabled)
    if (!enabled) {
      const audio = audioRef.current
      audioRef.current = null
      audio?.reportEnd?.()
      playerRef.current?.pause()
      playerRef.current = null
      audioQueueRef.current = []
      setAudioBlocked(false)
      setAudioError('')
      setVoiceActivity(prev => ({ ...prev, status: 'idle', speaking: false }))
    }
    else unlockAudio()
  }, [unlockAudio])
  
  const wsRef = useRef(null)
  const reconnectTimeoutRef = useRef(null)
  const reconnectAttemptsRef = useRef(0)
  const isConnectingRef = useRef(false)
  const shouldReconnectRef = useRef(true)
  const urlRef = useRef(activeUrl)

  useEffect(() => {
    if (hasExplicitUrl) {
      setActiveUrl(url)
      return undefined
    }
    if (!isDesktopApp()) {
      setActiveUrl(getWsUrl())
      return undefined
    }

    let cancelled = false
    const unlisten = onDesktopEvent((detail) => {
      if (detail?.type === 'backend-origin-ready') {
        if (detail.http_origin || detail.ws_origin) {
          applyBackendOrigin(detail, { emit: false })
        }
        if (!cancelled) {
          setActiveUrl(getWsUrl())
          if (detail.reason === 'restart') {
            setReconnectSeq((seq) => seq + 1)
          }
        }
      }
    })

    if (isBackendOriginReady()) {
      setActiveUrl(getWsUrl())
    } else {
      ensureBackendOrigin().then(() => {
        if (!cancelled) setActiveUrl(getWsUrl())
      })
    }

    return () => {
      cancelled = true
      unlisten()
    }
  }, [hasExplicitUrl, url])

  useEffect(() => {
    urlRef.current = activeUrl
  }, [activeUrl])

  const connect = useCallback(() => {
    // Don't connect if we shouldn't reconnect (component unmounted)
    if (!shouldReconnectRef.current) {
      return
    }
    
    // Prevent multiple simultaneous connection attempts
    if (isConnectingRef.current) {
      return
    }
    
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      return
    }
    
    if (wsRef.current) {
      try {
        wsRef.current.onclose = null // Prevent reconnect on manual close
        wsRef.current.close()
      } catch (e) {
        console.error('[WebSocket] Error closing existing connection:', e)
      }
      wsRef.current = null
    }
    
    isConnectingRef.current = true
    
    try {
      const ws = new WebSocket(urlRef.current)
      
      ws.onopen = () => {
        setConnected(true)
        reconnectAttemptsRef.current = 0
        isConnectingRef.current = false
      }

      ws.onclose = () => {
        setConnected(false)
        isConnectingRef.current = false
        
        // Only reconnect if component is still mounted
        if (!shouldReconnectRef.current) {
          return
        }
        
        const delay = Math.min(1000 * Math.pow(2, reconnectAttemptsRef.current), 30000)
        reconnectAttemptsRef.current += 1
        
        reconnectTimeoutRef.current = setTimeout(() => {
          connect()
        }, delay)
      }

      ws.onerror = (error) => {
        console.error('WebSocket error:', error)
        isConnectingRef.current = false
      }

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data)

          switch (data.type) {
            case 'connected':
              // A phone that was asleep may have missed a request that is still waiting for Confirm.
              fetch(`${backendHttpOrigin()}/api/v1/confirmations`).then(response => response.json()).then(result => {
                if (Array.isArray(result?.confirmations)) setConfirmations(result.confirmations.map(withExpiry))
              }).catch(() => {})
              break

            case 'confirmation_request':
              setConfirmations(prev => [...prev.filter(item => item.id !== data.data?.id), withExpiry(data.data)])
              break

            case 'confirmation_result':
              setConfirmations(prev => prev.filter(item => item.id !== data.data?.id))
              break
            
            case 'message':
              setMessages(prev => {
                const newMessages = [...prev, data.data]
                return newMessages
              })
              break
            
            case 'voice_activity':
              setVoiceActivity(audioRef.current && !audioRef.current.paused
                ? { ...data.data, status: 'speaking', speaking: true }
                : data.data)
              break
            
            case 'system_metric':
              setSystemMetrics(data.data)
              break
            
            case 'device_update':
            case 'esp32_update':
              setDeviceUpdates(data)
              break
            
            case 'voice_activate':
              setVoiceActivity(prev => ({ ...prev, status: 'listening' }))
              break
            
            case 'assistant_speaking':
              // Aiden is speaking - get the text for display
              setSpeakingText(data.data?.text || '')
              break
            
            case 'timer_update':
              // Timer state changed (created, cancelled, completed)
              setTimerUpdates(data.data)
              break

            case 'timer_event':
              // One timer's latest state (scheduled, updated, fired, progress, completed, failed, cancelled).
              if (data.data?.timer?.id) {
                const timer = data.data.timer
                setTimerStates(prev => ({ ...prev, [timer.id]: timer }))
              }
              break

            case 'booster_update':
              setBoosterUpdate(data.data)
              break
              
            case 'tts_audio':
              // Desktop WebView2 runs on the same PC as the Python TTS engine; never double-play local or phone audio here.
              if (!isDesktopApp() && data.data?.audio_uri && audioEnabledRef.current) {
                audioQueueRef.current.push(data.data)
                playNextAudio()
              }
              break

              
            case 'pong':
              break
            
            case 'ping':
              // Server is checking if we are alive
              ws.send(JSON.stringify({ type: 'pong' }))
              break
              
            default:
          }
        } catch (error) {
          console.error('Error parsing WebSocket message:', error)
        }
      }

      wsRef.current = ws
    } catch (error) {
      console.error('Error creating WebSocket:', error)
      isConnectingRef.current = false
    }
  }, [playNextAudio])

  useEffect(() => () => {
    audioRef.current?.reportEnd?.()
    audioRef.current?.pause()
    playerRef.current?.pause()
    playerRef.current = null
    audioRef.current = null
    audioQueueRef.current = []
  }, [])

  useEffect(() => {
    if (!activeUrl) return undefined
    urlRef.current = activeUrl
    shouldReconnectRef.current = true
    reconnectAttemptsRef.current = 0
    connect()

    const heartbeat = setInterval(() => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'ping' }))
      }
    }, 30000)

    return () => {
      shouldReconnectRef.current = false
      clearInterval(heartbeat)
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current)
        reconnectTimeoutRef.current = null
      }
      isConnectingRef.current = false
      if (wsRef.current) {
        // Remove event listeners to prevent reconnection on cleanup
        wsRef.current.onclose = null
        wsRef.current.onerror = null
        wsRef.current.close()
        wsRef.current = null
      }
    }
  }, [activeUrl, reconnectSeq, connect])

  const sendMessage = useCallback((type, data) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type, ...data }))
    } else {
      console.warn('WebSocket is not connected')
    }
  }, [])

  return {
    connected,
    messages,
    voiceActivity,
    systemMetrics,
    deviceUpdates,
    speakingText,
    timerUpdates,
    timerStates,
    boosterUpdate,
    confirmations,
    dismissConfirmation: id => setConfirmations(prev => prev.filter(item => item.id !== id)),
    sendMessage,
    audioBlocked,
    audioError,
    unlockAudio,
    resumeAudio,
    audioEnabled,
    toggleAudio,
  }
}

export default useWebSocket
