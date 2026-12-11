import strings from '@/features/live/live.strings'
import { FPS_CHOICES, LONG_EDGE_CHOICES, setLiveSettings, useLiveSettings } from '@/features/live/liveSettings'
import { transports } from '@/features/live/transports'
import { useLang, useStrings } from '@/lib/i18n'
import { Choice, Section } from '../Choice'

export const order = 40

/** 即時模式：連線方式（自動或指定傳輸）、每秒張數、影像大小。預設每秒 10 張、長邊 480。 */
export default function LiveSection() {
  const t = useStrings(strings)
  const lang = useLang()
  const settings = useLiveSettings()
  const options = [
    { value: 'auto', label: t.settingsAuto },
    ...transports.map((d) => ({ value: d.id, label: d.label[lang] })),
  ]
  const select = 'min-h-(--gc-tap) rounded-(--gc-radius) border border-(--gc-border) bg-(--gc-surface) px-(--gc-space-3)'
  return (
    <Section title={t.settingsTitle} hint={t.settingsHint}>
      <span className="text-(length:--gc-text-sm) font-medium">{t.settingsTransport}</span>
      <Choice
        name="live-transport"
        value={settings.transport}
        options={options}
        onChange={(transport) => setLiveSettings({ transport })}
      />
      <div className="grid grid-cols-2 gap-(--gc-space-3)">
        <label className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm) font-medium">
          {t.settingsFps}
          <select
            className={select}
            value={settings.fps}
            onChange={(e) => setLiveSettings({ fps: Number(e.target.value) })}
          >
            {FPS_CHOICES.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-(--gc-space-1) text-(length:--gc-text-sm) font-medium">
          {t.settingsLongEdge}
          <select
            className={select}
            value={settings.longEdge}
            onChange={(e) => setLiveSettings({ longEdge: Number(e.target.value) })}
          >
            {LONG_EDGE_CHOICES.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
      </div>
    </Section>
  )
}
