"""GroundedCoach：說話有根據的 AI 健身教練。"""

import os

# OpenCV 讀圖（imread、imdecode）先看檔頭的寬×高，超過這個像素數就丟 cv2.error，不配置記憶體
# （ROY-781 review 第 2 輪：3.4 KB 的 JPEG 解碼時配置約 1 GB）。cv2 載入時只讀一次這個環境變數，
# 所以放在套件最外層：API、MCP、CLI、pytest（tests/conftest.py 先 import groundedcoach.config）
# 都會在 cv2 之前設好。500 萬：合法最大的是 judge/imageprep 測試的 3000×1500（450 萬），
# live_reps 每邊 ≤ 1568（約 246 萬）；每張解碼最多約 15 MB。不影響 imwrite、imencode、讀影片檔的
# VideoCapture。setdefault：已經設了（操作者自己調）就不蓋掉。
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", "5000000")
