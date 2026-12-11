import React from 'react'
import { Zap, Shield, Sparkles } from 'lucide-react'
import './booster.css'

const ACTION_LABEL = { close: 'Close', closed: 'Close', suspend: 'Sleep', suspended: 'Sleep', eco: 'Eco', keep: 'Keep' }

// Honest account of the last boost: what changed, what matched nothing, what was protected or refused.
export default function BoostSummary({
  lastApply, summary, changedCount, notRunning, hasPendingChanges, profileMismatch, activeProfileName, pendingCount,
}) {
  const protectedRules = summary?.protected || []
  const power = summary?.power_plan
  const clean = summary?.memory_clean
  return (
    <section className="booster-managed-tray" aria-label="What the last boost did">
      <div className="booster-section-head">
        <h2><Zap size={15} /> What {lastApply.profile_name} did</h2>
        <small>
          {changedCount} changed · {notRunning.length} not running
          {lastApply.skipped_count ? ` · ${lastApply.skipped_count} couldn't be touched` : ''}
        </small>
      </div>
      {notRunning.length > 0 && (
        <>
          <p className="booster-hero-desc" style={{ marginBottom: 8 }}>
            These profile rules matched nothing because the apps weren't running. They apply if you open them and press Apply changes:
          </p>
          <div className="booster-chip-list">
            {notRunning.map(item => (
              <span key={item.key} className="booster-rule-tag" title={item.key}>
                {item.display_name} · {ACTION_LABEL[item.action] || item.action}
              </span>
            ))}
          </div>
        </>
      )}
      {protectedRules.length > 0 && (
        <p className="booster-hero-desc" style={{ marginTop: 10 }}>
          <Shield size={11} /> Skipped on purpose (protected): {protectedRules.map(p => p.display_name).join(', ')}.
        </p>
      )}
      {power && (
        <p className="booster-hero-desc" style={{ marginTop: 10 }}>
          Power plan: {power.changed ? `switched to ${power.name}` : power.skipped_reason === 'on_battery' ? 'left alone (on battery)' : power.name ? `already ${power.name}` : 'unchanged'}.
        </p>
      )}
      {clean && (
        <p className="booster-hero-desc" style={{ marginTop: 10 }}>
          <Sparkles size={11} /> Memory: {clean.message}
        </p>
      )}
      {hasPendingChanges && (
        <p className="booster-hero-desc" style={{ marginTop: 10 }}>
          {profileMismatch
            ? `You switched to ${activeProfileName}; it is not applied yet.`
            : `${pendingCount} rule${pendingCount === 1 ? '' : 's'} changed since the boost started.`}{' '}
          Use <strong>Apply changes</strong> at the top.
        </p>
      )}
    </section>
  )
}
