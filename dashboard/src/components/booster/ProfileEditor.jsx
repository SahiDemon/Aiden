import React from 'react'
import { Pencil, X, Trash2, Plus, Save, RotateCcw } from 'lucide-react'
import './booster.css'

// Modal editor for a boost profile: name, description, power plan toggle and per-app rules.
export default function ProfileEditor({
  editor, setEditor, apps, exe, setExe, action, setAction,
  onSetRule, onRemoveRule, onAddRule, onSave, onReset, onClose,
}) {
  return (
      <div className="booster-modal-backdrop" role="presentation" onClick={() => onClose()}>
        <div
          className="booster-modal"
          role="dialog"
          aria-modal="true"
          aria-label={`Edit ${editor.name || 'profile'}`}
          onClick={e => e.stopPropagation()}
          onKeyDown={e => { if (e.key === 'Escape') onClose() }}
        >
          <div className="booster-section-head">
            <h2><Pencil size={15} /> Edit profile</h2>
            <button type="button" className="booster-chip-x" aria-label="Close editor" onClick={() => onClose()}>
              <X size={14} />
            </button>
          </div>

          <label className="booster-field">
            <span>Name</span>
            <input type="text" value={editor.name} onChange={e => setEditor(prev => ({ ...prev, name: e.target.value }))} />
          </label>
          <label className="booster-field">
            <span>Description</span>
            <input type="text" value={editor.description} onChange={e => setEditor(prev => ({ ...prev, description: e.target.value }))} />
          </label>
          <div className="booster-toggle-row">
            <div>
              <strong>Switch power plan</strong>
              <small>Use the High Performance plan while this profile is boosting.</small>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="Switch power plan"
              aria-checked={Boolean(editor.switch_power_plan)}
              className={`booster-switch ${editor.switch_power_plan ? 'on' : ''}`}
              onClick={() => setEditor(prev => ({ ...prev, switch_power_plan: !prev.switch_power_plan }))}
            />
          </div>

          <h3 className="booster-modal-subhead">App rules ({Object.keys(editor.app_rules).length})</h3>
          <div className="booster-rule-editor">
            {Object.keys(editor.app_rules).length === 0 && (
              <p className="booster-hero-desc">No rules yet. Add apps below by their .exe name.</p>
            )}
            {Object.entries(editor.app_rules).sort(([a], [b]) => a.localeCompare(b)).map(([ruleExe, ruleAction]) => (
              <div key={ruleExe} className="booster-rule-row">
                <span title={ruleExe}>{ruleExe}{apps.some(a => a.key === ruleExe) ? <em> · running</em> : null}</span>
                <select
                  className="booster-select-input"
                  aria-label={`Action for ${ruleExe}`}
                  value={ruleAction}
                  onChange={e => onSetRule(ruleExe, e.target.value)}
                >
                  <option value="keep">Keep</option>
                  <option value="eco">Eco</option>
                  <option value="suspend">Super Sleep</option>
                  <option value="close">Close</option>
                </select>
                <button type="button" className="booster-chip-x" aria-label={`Remove ${ruleExe}`} onClick={() => onRemoveRule(ruleExe)}>
                  <Trash2 size={12} />
                </button>
              </div>
            ))}
          </div>

          <form className="booster-inline-form" onSubmit={onAddRule} style={{ marginTop: 10 }}>
            <input
              type="text"
              list="booster-running-exes"
              placeholder="App exe (e.g. chrome.exe)"
              aria-label="App executable"
              value={exe}
              onChange={e => setExe(e.target.value)}
              style={{ flex: 1, minWidth: 180 }}
            />
            <datalist id="booster-running-exes">
              {apps.map(a => <option key={a.key} value={a.key}>{a.display_name}</option>)}
            </datalist>
            <select aria-label="New rule action" value={action} onChange={e => setAction(e.target.value)}>
              <option value="close">Close</option>
              <option value="suspend">Super Sleep</option>
              <option value="eco">Eco</option>
              <option value="keep">Keep</option>
            </select>
            <button type="submit" className="booster-secondary-btn">
              <Plus size={13} />
              Add app
            </button>
          </form>

          <div className="booster-mini-actions" style={{ marginTop: 6 }}>
            {editor.builtin && (
              <button type="button" className="booster-secondary-btn" onClick={onReset}>
                <RotateCcw size={13} />
                Reset to default
              </button>
            )}
            <button type="button" className="booster-secondary-btn" onClick={() => onClose()}>Cancel</button>
            <button type="button" className="booster-secondary-btn booster-save-btn" onClick={onSave}>
              <Save size={13} />
              Save profile
            </button>
          </div>
        </div>
      </div>
  )
}
