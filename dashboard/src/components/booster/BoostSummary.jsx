import React from 'react'
import { Zap, Shield } from 'lucide-react'
import './booster.css'

// Only what needs attention after a boost: rules skipped on purpose, apps that could not be touched, and
// rules that changed since. What was freed and the power plan are already in the banner above.
export default function BoostSummary({
  lastApply, summary, changedCount, hasPendingChanges, profileMismatch, activeProfileName, pendingCount,
}) {
  const protectedRules = summary?.protected || []
  const skipped = lastApply.skipped_count || 0
  if (!protectedRules.length && !skipped && !hasPendingChanges) return null
  return (
    <section className="booster-managed-tray" aria-label="What the last boost did">
      <div className="booster-section-head">
        <h2><Zap size={15} /> What {lastApply.profile_name} did</h2>
        <small>
          {changedCount} changed{skipped ? ` · ${skipped} couldn't be touched` : ''}
        </small>
      </div>
      {protectedRules.length > 0 && (
        <p className="booster-hero-desc">
          <Shield size={11} /> Skipped on purpose (protected): {protectedRules.map(p => p.display_name).join(', ')}.
        </p>
      )}
      {hasPendingChanges && (
        <p className="booster-hero-desc" style={{ marginTop: protectedRules.length ? 10 : 0 }}>
          {profileMismatch
            ? `You switched to ${activeProfileName}; it is not applied yet.`
            : `${pendingCount} rule${pendingCount === 1 ? '' : 's'} changed since the boost started.`}{' '}
          Use <strong>Apply changes</strong> at the top.
        </p>
      )}
    </section>
  )
}
