import React from 'react'
import {
  Activity,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Settings,
  Zap,
} from 'lucide-react'
import { desktopActions, isDesktopApp } from '../../lib/desktop'

const MODE_LABELS = {
  chat: 'Conversation',
  voice: 'Voice studio',
  live: 'Live',
  booster: 'Game Booster',
}

const DesktopTitlebar = ({
  mode,
  connected,
  voiceStatus,
  boosterActive,
  panelOpen,
  onTogglePanel,
  onOpenSettings,
  maximized,
  compactSidebar,
  onToggleCompactSidebar,
  alwaysOnTop,
  onToggleAlwaysOnTop,
  minimizeToTrayOnClose,
}) => {
  if (!isDesktopApp()) return null

  const statusText = !connected
    ? 'Reconnecting…'
    : voiceStatus === 'speaking'
      ? 'Speaking'
      : voiceStatus === 'listening'
        ? 'Listening'
        : voiceStatus === 'processing'
          ? 'Thinking'
          : boosterActive
            ? 'Boosted'
            : 'Ready'

  const statusClass = !connected
    ? 'offline'
    : voiceStatus === 'speaking' || voiceStatus === 'listening' || voiceStatus === 'processing'
      ? 'active'
      : boosterActive
        ? 'boosted'
        : 'online'

  const handleDragMouseDown = (event) => {
    if (event.button !== 0) return
    if (event.target.closest('button')) return
    if (event.detail === 2) {
      void desktopActions.toggleMaximize()
      return
    }
    void desktopActions.startDragging()
  }

  return (
    <div
      className="desktop-titlebar"
      data-tauri-drag-region
      onMouseDown={handleDragMouseDown}
      role="banner"
      aria-label="Application titlebar"
    >
      <div className="desktop-titlebar-left" data-tauri-drag-region>
        <button
          type="button"
          className="desktop-tb-icon"
          onClick={onToggleCompactSidebar}
          title={compactSidebar ? 'Expand sidebar (Ctrl+B)' : 'Compact sidebar (Ctrl+B)'}
          aria-label={compactSidebar ? 'Expand sidebar' : 'Compact sidebar'}
        >
          {compactSidebar ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
        </button>

        <span className="desktop-tb-mark" aria-hidden="true">a</span>
        <span className="desktop-tb-title" data-tauri-drag-region>Aiden</span>
        <span className="desktop-tb-sep" aria-hidden="true">/</span>
        <span className="desktop-tb-section" data-tauri-drag-region>
          {MODE_LABELS[mode] || 'Conversation'}
        </span>

        <span className={`desktop-tb-pill ${statusClass}`} data-tauri-drag-region>
          <i className="desktop-tb-dot" aria-hidden="true" />
          {boosterActive && connected && voiceStatus === 'idle' ? <Zap size={10} aria-hidden="true" /> : null}
          <span>{statusText}</span>
        </span>
      </div>

      <div className="desktop-titlebar-right">
        <button
          type="button"
          className={`desktop-tb-icon ${alwaysOnTop ? 'pinned' : ''}`}
          onClick={onToggleAlwaysOnTop}
          title={alwaysOnTop ? 'Unpin window from top' : 'Pin window always on top'}
          aria-label={alwaysOnTop ? 'Unpin window from top' : 'Pin window always on top'}
          aria-pressed={alwaysOnTop}
        >
          <Pin size={14} />
        </button>

        <button
          type="button"
          className={`desktop-tb-icon ${panelOpen ? 'pinned' : ''}`}
          onClick={onTogglePanel}
          title="PC & devices panel"
          aria-label="Toggle PC and devices"
          aria-expanded={panelOpen}
        >
          <Activity size={14} />
        </button>

        <button
          type="button"
          className="desktop-tb-icon"
          onClick={onOpenSettings}
          title="Settings (Ctrl+,)"
          aria-label="Open settings"
        >
          <Settings size={14} />
        </button>

        <span className="desktop-tb-divider" aria-hidden="true" />

        <div className="desktop-window-controls" role="group" aria-label="Window controls">
          <button
            type="button"
            className="desktop-win-btn"
            onClick={() => void desktopActions.minimize()}
            title="Minimize"
            aria-label="Minimize window"
          >
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
              <path d="M1 5.5h8" stroke="currentColor" strokeWidth="1.15" strokeLinecap="round" />
            </svg>
          </button>

          <button
            type="button"
            className="desktop-win-btn"
            onClick={() => void desktopActions.toggleMaximize()}
            title={maximized ? 'Restore down' : 'Maximize'}
            aria-label={maximized ? 'Restore window' : 'Maximize window'}
          >
            {maximized ? (
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                <rect x="1.5" y="3" width="5.5" height="5.5" rx="0.8" fill="none" stroke="currentColor" strokeWidth="1.1" />
                <path d="M3.2 3V2a.8.8 0 0 1 .8-.8h4.2a.8.8 0 0 1 .8.8v4.2a.8.8 0 0 1-.8.8H7" fill="none" stroke="currentColor" strokeWidth="1.1" />
              </svg>
            ) : (
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                <rect x="1.5" y="1.5" width="7" height="7" rx="0.9" fill="none" stroke="currentColor" strokeWidth="1.1" />
              </svg>
            )}
          </button>

          <button
            type="button"
            className="desktop-win-btn close"
            onClick={() => void desktopActions.close()}
            title={minimizeToTrayOnClose ? 'Minimize to system tray' : 'Quit Aiden'}
            aria-label={minimizeToTrayOnClose ? 'Minimize to system tray' : 'Close Aiden'}
          >
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
              <path d="M2 2l6 6M8 2L2 8" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  )
}

export default DesktopTitlebar
