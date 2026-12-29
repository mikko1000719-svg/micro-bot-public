# -*- coding: utf-8 -*-
"""
自動錄影腳本 - 自動開始錄影
"""

import mss
import time
import numpy as np
import cv2
import sys

def auto_record(duration=60, output_file="auto_recording.mp4", fps=30):
    """自動錄影指定時間"""
    print(f"🎥 自動錄影開始，時長: {duration} 秒")
    print(f"📁 輸出文件: {output_file}")

    with mss.mss() as sct:
        # 獲取主屏幕
        monitor = sct.monitors[1]
        width = monitor["width"]
        height = monitor["height"]

        # 設置視頻編碼器
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        out = cv2.VideoWriter(output_file, fourcc, fps, (width, height))

        print(f"📺 錄影區域: {width}x{height}")
        print(f"⏱️  錄影中... ({duration} 秒)")

        start_time = time.time()
        frame_count = 0

        while time.time() - start_time < duration:
            # 截圖
            screenshot = sct.grab(monitor)
            # 轉換為 numpy array
            img = np.array(screenshot)
            # 轉換顏色格式
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
            # 寫入視頻
            out.write(img)
            frame_count += 1

            # 控制幀率
            time.sleep(1 / fps)

        out.release()
        print(f"✅ 錄影完成！共錄製 {frame_count} 幀")
        print(f"📁 文件已保存: {output_file}")

if __name__ == "__main__":
    duration = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    output_file = sys.argv[2] if len(sys.argv) > 2 else "auto_recording.mp4"

    auto_record(duration=duration, output_file=output_file)
