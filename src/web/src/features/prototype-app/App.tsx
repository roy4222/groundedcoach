/** PROTOTYPE（丟棄用）第二版：版本 A 當主畫面，補齊其他頁，接真後端。掛在 /proto 底下。 */
import { Route, Routes } from 'react-router'
import { ensureLive } from './api'
import { Shell } from './hud'
import { ExercisePicker } from './figure'
import LivePage from './LivePage'
import { ExercisesPage, HistoryPage, OverviewPage, SettingsPage, UploadPage } from './pages'
import ReportPage from './ReportPage'

// 載入這個模組時就切到真後端（不在 render 裡改設定），之後的請求都打 /api
ensureLive()

export default function ProtoApp() {
  return (
    <Shell>
      <Routes>
        <Route index element={<OverviewPage />} />
        <Route path="live" element={<ExercisePicker title="即時訓練" sub="先選動作" to={(ex) => `/proto/live/${ex}`} />} />
        <Route path="live/:ex" element={<LivePage />} />
        <Route path="upload" element={<ExercisePicker title="上傳影片" sub="先選動作" to={(ex) => `/proto/upload/${ex}`} />} />
        <Route path="upload/:ex" element={<UploadPage />} />
        <Route path="report/:sessionId" element={<ReportPage />} />
        <Route path="history" element={<HistoryPage />} />
        <Route path="exercises" element={<ExercisesPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Routes>
    </Shell>
  )
}
