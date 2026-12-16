"""起点 TCaptcha 点选：提示识别 + 目标定位（sidecar 用）。

视觉接口由调用方传入（WebUI 验证码设置 / 环境变量）；对外只暴露：
    solve_positions(bg_bytes, sprite_bytes, vision=None) -> ([(x, y), ...], info_dict)
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.request

import cv2
import numpy as np

def env_vision_settings():
    """环境变量兜底；正常由 WebUI 的 captcha_service 设置传入。"""
    return {
        "base": os.environ.get("TCAP_VISION_BASE", "").rstrip("/"),
        "key": os.environ.get("TCAP_VISION_KEY", ""),
        "model": os.environ.get("TCAP_VISION_MODEL", ""),
        "timeout": float(os.environ.get("TCAP_VISION_TIMEOUT", "150")),
    }


CELL = 110
TOPK_PER_HINT = 2


# ------------------------------------------------------------------ 视觉
def ask_vision(png_bytes: bytes, n_hint: int, vision=None) -> str:
    vision = vision or env_vision_settings()
    base = str(vision.get("base") or "").rstrip("/")
    model = str(vision.get("model") or "")
    key = str(vision.get("key") or "")
    timeout = float(vision.get("timeout") or 150)
    if not base or not model:
        raise RuntimeError("视觉 API 未配置（请在验证码设置中填写端点与模型）")
    b64 = base64.b64encode(png_bytes).decode()
    prompt = (
        f"这是验证码对照图。上排 H1..H{n_hint} 是提示里要依次点击的 {n_hint} 个符号；"
        "下排 C0..Cn 是从背景图检测出的候选目标（部分候选是背景自然景物，不是目标）。"
        "请逐个比较形状（注意候选可能被旋转或放大，只看图形本身是否一致，忽略背景颜色）。"
        "每个提示必须从给出的候选编号中挑一个，不允许重复使用同一候选。只输出一行："
        + " ".join(f"H{i+1}=C?" for i in range(n_hint))
    )
    body = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]}],
        "max_tokens": 120,
        "temperature": 0,
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    r = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())
    return r["choices"][0]["message"]["content"].strip()


# ------------------------------------------------------------------ CV
def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    return inter / float(aw * ah + bw * bh - inter)


def detect_targets(bg_bgr, th=25):
    g = cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2GRAY)
    _, m = cv2.threshold(g, th, 255, cv2.THRESH_BINARY_INV)
    m2 = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=1)
    m2 = cv2.morphologyEx(m2, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m2, 8)
    cands = []
    for i in range(1, n):
        x, y, w, h, area = st[i]
        if not (14 <= w <= 140 and 14 <= h <= 140) or w * h < 400:
            continue
        roi = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
        fill = roi.sum() / float(w * h)
        if not (0.05 <= fill <= 0.62):
            continue
        cands.append({"box": (int(x), int(y), int(w), int(h))})
    merged = []
    for c in sorted(cands, key=lambda c: -c["box"][2] * c["box"][3]):
        if any(_iou(c["box"], m_["box"]) > 0.55 for m_ in merged):
            continue
        merged.append(c)
    merged.sort(key=lambda c: (c["box"][1], c["box"][0]))
    for idx, c in enumerate(merged):
        c["id"] = f"C{idx}"
    return merged


def split_hints(sprite_bgr, n=3):
    h, w = sprite_bgr.shape[:2]
    step = w / n
    out = []
    for i in range(n):
        x0, x1 = int(round(i * step)), int(round((i + 1) * step))
        cell = sprite_bgr[:, x0:x1]
        g = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
        _, m = cv2.threshold(g, 110, 255, cv2.THRESH_BINARY_INV)
        ys, xs = np.where(m > 0)
        out.append(m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(xs) else None)
    return [h for h in out if h is not None]


def _norm(mask, size=96):
    h, w = mask.shape
    side = max(h, w)
    pad = int(side * 0.12) + 2
    canvas = np.zeros((side + 2 * pad, side + 2 * pad), np.uint8)
    oy, ox = (side - h) // 2 + pad, (side - w) // 2 + pad
    canvas[oy:oy + h, ox:ox + w] = mask
    return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA) > 127


def shape_score(hint_mask, region_mask):
    A = _norm((hint_mask > 0).astype(np.uint8) * 255, 96)
    B = _norm(region_mask.astype(np.uint8) * 255, 96)
    ar_a = hint_mask.shape[1] / hint_mask.shape[0]
    ar_b = region_mask.shape[1] / region_mask.shape[0]
    ar_pen = min(ar_a, ar_b) / max(ar_a, ar_b)
    dtB = cv2.distanceTransform((~B).astype(np.uint8), cv2.DIST_L2, 3)
    dtA = cv2.distanceTransform((~A).astype(np.uint8), cv2.DIST_L2, 3)
    sym = (float(dtB[A].mean()) + float(dtA[B].mean())) / 2.0
    k = np.ones((5, 5), np.uint8)
    Ai = cv2.dilate(A.astype(np.uint8), k) > 0
    Bi = cv2.dilate(B.astype(np.uint8), k) > 0
    inter = np.logical_and(Ai, Bi).sum()
    union = np.logical_or(Ai, Bi).sum()
    iou = inter / union if union else 0.0
    return 0.55 * (1.0 / (1.0 + sym)) + 0.30 * iou + 0.15 * ar_pen


def region_mask(bg_bgr, box):
    x, y, w, h = box
    g = cv2.cvtColor(bg_bgr[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    _, m = cv2.threshold(g, 25, 1, cv2.THRESH_BINARY_INV)
    return m.astype(np.uint8)


def build_montage(bg, hints, cands):
    def cellimg(img, label, color):
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        im = cv2.resize(img, (CELL, CELL), interpolation=cv2.INTER_CUBIC)
        im = cv2.copyMakeBorder(im, 30, 6, 6, 6, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        cv2.putText(im, label, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.72, color, 2)
        return im

    row1 = [cellimg(h, f"H{i+1}", (0, 0, 200)) for i, h in enumerate(hints)]
    row2 = []
    for c in cands:
        x, y, w, h = c["box"]
        p = 8
        x0, y0 = max(x - p, 0), max(y - p, 0)
        x1, y1 = min(x + w + p, bg.shape[1]), min(y + h + p, bg.shape[0])
        row2.append(cellimg(bg[y0:y1, x0:x1], c["id"], (0, 130, 0)))
    cols = max(len(row1), len(row2))
    cw = CELL + 12
    canvas = np.full((2 * (CELL + 36) + 22, cols * cw, 3), 255, np.uint8)
    for i, im in enumerate(row1):
        canvas[0:im.shape[0], i * cw:i * cw + im.shape[1]] = im
    for i, im in enumerate(row2):
        y0 = CELL + 36
        canvas[y0:y0 + im.shape[0], i * cw:i * cw + im.shape[1]] = im
    ok, buf = cv2.imencode(".png", canvas)
    return buf.tobytes() if ok else b""


def solve_positions(bg_bytes: bytes, sprite_bytes: bytes, vision=None):
    """返回 (positions, info)。positions 是按提示顺序的 [(x, y), ...]。"""
    bg = cv2.imdecode(np.frombuffer(bg_bytes, np.uint8), cv2.IMREAD_COLOR)
    sp = cv2.imdecode(np.frombuffer(sprite_bytes, np.uint8), cv2.IMREAD_COLOR)
    if bg is None or sp is None:
        raise RuntimeError("背景图或提示图解码失败")

    hints = split_hints(sp)
    if not hints:
        raise RuntimeError("提示图切分失败")
    cands = detect_targets(bg)
    if not cands:
        raise RuntimeError("未检测到候选目标")
    for c in cands:
        c["mask"] = region_mask(bg, c["box"])

    score_mat = {c["id"]: [shape_score(hm, c["mask"]) for hm in hints] for c in cands}
    keep = []
    for hi in range(len(hints)):
        for c in sorted(cands, key=lambda c: -score_mat[c["id"]][hi])[:TOPK_PER_HINT]:
            if c["id"] not in keep:
                keep.append(c["id"])
    keep.sort(key=lambda s: int(s[1:]))
    subset = [c for c in cands if c["id"] in keep]

    info = {"hints": len(hints), "candidates": len(cands), "sent": [c["id"] for c in subset]}
    answer, ids = "", {}
    try:
        png = build_montage(bg, hints, subset)
        answer = ask_vision(png, len(hints), vision)
        info["vision_answer"] = answer
        for tok in re.split(r"[\s,，;；]+", answer):
            m = re.fullmatch(r"H(\d+)\s*=\s*C?(\d+)", tok.strip(), re.I)
            if m:
                ids[int(m.group(1))] = int(m.group(2))
    except Exception as e:
        info["vision_error"] = f"{type(e).__name__}: {e}"

    subset_ids = {int(c["id"][1:]) for c in subset}
    byid = {int(c["id"][1:]): c for c in cands}
    valid, used = True, set()
    for i in range(len(hints)):
        cid = ids.get(i + 1)
        if cid is None or cid not in subset_ids or cid in used:
            valid = False
            break
        used.add(cid)

    positions = []
    if valid:
        info["source"] = "vision"
        for i in range(len(hints)):
            x, y, w, h = byid[ids[i + 1]]["box"]
            positions.append([x + w // 2, y + h // 2])
    else:
        info["source"] = "cv-fallback"
        used2 = set()
        for i in range(len(hints)):
            for c in sorted(cands, key=lambda c: -score_mat[c["id"]][i]):
                cid = int(c["id"][1:])
                if cid in used2:
                    continue
                used2.add(cid)
                x, y, w, h = c["box"]
                positions.append([x + w // 2, y + h // 2])
                break
    if len(positions) != len(hints):
        raise RuntimeError(f"点位数量不符 ({len(positions)} != {len(hints)})")
    info["positions"] = positions
    return positions, info


# ------------------------------------------------------------------ 滑块
CANON_SHAPES = ((78, 91), (91, 78), (78, 78))
HOLE_OFFSET = (22, 20)   # 缺口 bbox -> piece 左上角的固定偏移（实测标定）


def detect_hole(bg_bgr):
    """定位滑块缺口：Canny + 轮廓尺寸签名（缺口形状固定 ~78x91）。

    返回 (hole_bbox, error) —— hole_bbox = (x, y, w, h) 或 None。
    """
    g = cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2GRAY)
    e = cv2.Canny(g, 40, 120)
    cnts, _ = cv2.findContours(e, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cands = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        a = cv2.contourArea(c)
        if not (68 <= w <= 110 and 68 <= h <= 110 and 4200 <= a <= 7600):
            continue
        # 与标准缺口尺寸的距离，越小越可信
        d = min(abs(w - cw) + abs(h - ch) for cw, ch in CANON_SHAPES)
        cands.append((d, -a, x, y, w, h))
    if not cands:
        return None, "no hole contour"
    cands.sort()
    d, _, x, y, w, h = cands[0]
    return (int(x), int(y), int(w), int(h)), f"size_delta={d}"


def solve_slider(bg_bytes: bytes, init_pos):
    """返回 (target_x, target_y, info)。target 是拼图块左上角的最终坐标。"""
    bg = cv2.imdecode(np.frombuffer(bg_bytes, np.uint8), cv2.IMREAD_COLOR)
    if bg is None:
        raise RuntimeError("背景图解码失败")
    hole, note = detect_hole(bg)
    if not hole:
        raise RuntimeError(f"缺口定位失败: {note}")
    hx, hy, hw, hh = hole
    tx, ty = hx - HOLE_OFFSET[0], hy - HOLE_OFFSET[1]
    info = {"hole": hole, "note": note, "target": [tx, ty], "init_pos": list(init_pos)}
    return tx, ty, info
