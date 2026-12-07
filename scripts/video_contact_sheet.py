# -*- coding: utf-8 -*-
"""
监控录像 → 时间轴联系表 + 时间戳放大图
用法: python video_contact_sheet.py <视频路径> <输出目录> [抽帧间隔秒=30]
依赖: ffmpeg 在 PATH 或 CONFIG_FFMPEG 指定; PIL
注意: 不用 ffmpeg drawtext (本机 fontconfig 缺配置会段错误), 改 PIL 拼图加标注
"""
import sys, os, glob, subprocess
from PIL import Image, ImageDraw

FFMPEG = os.environ.get("CONFIG_FFMPEG", "")
if not FFMPEG:
    candidates = glob.glob(os.path.expanduser(
        "~/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg*/ffmpeg-*/bin/ffmpeg.exe"))
    FFMPEG = candidates[0] if candidates else "ffmpeg"

def probe_duration(video):
    ffprobe = FFMPEG.replace("ffmpeg.exe", "ffprobe.exe")
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", video], text=True, stderr=subprocess.DEVNULL)
    return float(out.strip())

def main():
    if len(sys.argv) < 3:
        print(__doc__.strip()); sys.exit(1)
    video, outdir = sys.argv[1], sys.argv[2]
    step = int(sys.argv[3]) if len(sys.argv) > 3 else 30
    os.makedirs(outdir, exist_ok=True)
    dur = probe_duration(video)
    times = list(range(0, int(dur) + 1, step))
    print(f"视频时长 {dur:.1f}s, 每 {step}s 抽帧, 共 {len(times)} 帧")

    frames = []
    for t in times:
        f = os.path.join(outdir, f"f_{t:05d}.jpg")
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", str(t),
                        "-i", video, "-vf", "scale=440:-1", "-frames:v", "1", f],
                       check=True)
        frames.append((t, f))

    # 3列联系表
    ims = [Image.open(f).convert("RGB") for _, f in frames]
    w, h = ims[0].size
    cols, pad, lab = 3, 6, 24
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + lab + pad) + pad), (245, 245, 245))
    dr = ImageDraw.Draw(sheet)
    for i, ((t, _), im) in enumerate(zip(frames, ims)):
        c, r = i % cols, i // cols
        x, y = pad + c * (w + pad), pad + r * (h + lab + pad)
        dr.text((x + 2, y + 4), f"+{t}s", fill=(0, 0, 0))
        sheet.paste(im, (x, y + lab))
    sheet_path = os.path.join(outdir, "时间轴联系表.jpg")
    sheet.save(sheet_path, quality=88)
    print(f"联系表: {sheet_path} ({sheet.size[0]}x{sheet.size[1]})")

    # 首帧左上角时间戳放大 (裁切区域可按案调整: crop_x,crop_y,crop_w,crop_h)
    crop = (0, 0, min(300, w), min(50, h))
    stamp = ims[0].crop(crop).resize((crop[2] * 6, crop[3] * 6), Image.LANCZOS)
    stamp_path = os.path.join(outdir, "时间戳_放大核读.png")
    stamp.save(stamp_path)
    print(f"时间戳放大: {stamp_path} —— 必须人工逐字核读, 禁止凭缩略图下结论")
    print("完成。所有图片留在输出目录, 注意保密, 用毕按需清理。")

if __name__ == "__main__":
    main()
