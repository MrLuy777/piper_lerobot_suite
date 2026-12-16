"""生成可打印的 A4 ArUco 标签页(4 个标签,ID 0-3)。

用法: python scripts/make_aruco_sheet.py [--size-mm 60] [--out captures/aruco_sheet.pdf]
打印时务必选择 "实际大小 / 100%",不要"适应页面",并用尺子核对下方 100mm 刻度条。
"""
import argparse

import cv2
import numpy as np
from PIL import Image

DPI = 300
A4_MM = (210, 297)


def mm(v):
    return int(round(v / 25.4 * DPI))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size-mm", type=float, default=60, help="标签黑框边长(mm)")
    ap.add_argument("--out", default="captures/aruco_sheet.pdf")
    args = ap.parse_args()

    W, H = mm(A4_MM[0]), mm(A4_MM[1])
    page = np.full((H, W), 255, np.uint8)
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    s = mm(args.size_mm)

    # 2x2 布局,每个标签四周留白 >= 一个格子宽度
    cx = [W // 4, 3 * W // 4]
    cy = [H // 5, 3 * H // 5 - mm(10)]
    ids = iter(range(4))
    for y in cy:
        for x in cx:
            i = next(ids)
            m = cv2.aruco.generateImageMarker(d, i, s)
            x0, y0 = x - s // 2, y - s // 2
            page[y0:y0 + s, x0:x0 + s] = m
            cv2.putText(page, f"ID {i}  DICT_5X5_100  {args.size_mm:.0f}mm", (x0, y0 + s + mm(8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2, cv2.LINE_AA)

    # 100mm 刻度条,用于核对打印比例
    bx, by = (W - mm(100)) // 2, H - mm(25)
    cv2.rectangle(page, (bx, by), (bx + mm(100), by + mm(4)), 0, -1)
    cv2.putText(page, "100 mm - print at 100% scale", (bx, by - mm(3)),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2, cv2.LINE_AA)

    Image.fromarray(page).save(args.out, "PDF", resolution=DPI)
    Image.fromarray(page).save(args.out.replace(".pdf", ".png"))
    print("saved", args.out)


if __name__ == "__main__":
    main()
