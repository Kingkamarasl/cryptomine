import { useState } from 'react'

import type { CpanelSetting } from '../../lib/cpanel'
import { Button } from '../ui'

export interface TypedSettingEditorProps {
  setting: CpanelSetting
  disabled?: boolean
  onSave: (key: string, value: string, reason: string) => void
}

const LABEL_CLASS = 'mb-1.5 block text-sm font-medium text-text-secondary'

function normaliseValue(setting: CpanelSetting): string {
  if (setting.value_type === 'boolean') {
    return setting.value.toLowerCase() === 'true' ? 'true' : 'false'
  }
  return setting.value
}

/**
 * Typed editor for a single platform setting.
 *
 * Renders the value control according to the setting's declared `value_type`
 * plus a reason input and a Save button. Pending dual-approval state is
 * displayed by the parent list; this component only edits and renders the
 * current value.
 */
export function TypedSettingEditor({ setting, disabled = false, onSave }: TypedSettingEditorProps) {
  const [value, setValue] = useState(() => normaliseValue(setting))
  const [reason, setReason] = useState('')
  const [previousKey, setPreviousKey] = useState(setting.key)
  const [previousValue, setPreviousValue] = useState(setting.value)

  // Resynchronise when the parent supplies a different setting (or a new
  // value after a reload) without clobbering in-progress edits on re-renders
  // that merely pass a fresh object identity with the same key/value.
  if (setting.key !== previousKey || setting.value !== previousValue) {
    setPreviousKey(setting.key)
    setPreviousValue(setting.value)
    setValue(normaliseValue(setting))
    if (setting.key !== previousKey) setReason('')
  }

  const valueType = setting.value_type
  const slug = setting.key.replace(/[^a-zA-Z0-9_-]+/g, '-')
  const valueId = `setting-${slug}-value`
  const reasonId = `setting-${slug}-reason`
  const canSave = !disabled && reason.trim().length > 0

  function handleSave() {
    const trimmedReason = reason.trim()
    if (disabled || !trimmedReason) return
    onSave(setting.key, value, trimmedReason)
    setReason('')
  }

  return (
    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-40 flex-1">
        <label htmlFor={valueId} className={LABEL_CLASS}>
          Value
        </label>
        {valueType === 'boolean' ? (
          <select
            id={valueId}
            className="input"
            value={value}
            disabled={disabled}
            onChange={(event) => setValue(event.target.value)}
          >
            <option value="true">True</option>
            <option value="false">False</option>
          </select>
        ) : valueType === 'integer' || valueType === 'decimal' ? (
          <input
            id={valueId}
            className="input"
            type="number"
            step={valueType === 'integer' ? '1' : 'any'}
            value={value}
            disabled={disabled}
            onChange={(event) => setValue(event.target.value)}
          />
        ) : (
          <input
            id={valueId}
            className="input"
            type="text"
            value={value}
            disabled={disabled}
            onChange={(event) => setValue(event.target.value)}
          />
        )}
      </div>
      <div className="min-w-40 flex-1">
        <label htmlFor={reasonId} className={LABEL_CLASS}>
          Reason
        </label>
        <input
          id={reasonId}
          className="input"
          type="text"
          value={reason}
          disabled={disabled}
          onChange={(event) => setReason(event.target.value)}
          placeholder="Reason for this change"
        />
      </div>
      <Button type="button" onClick={handleSave} disabled={!canSave}>
        Save
      </Button>
    </div>
  )
}
