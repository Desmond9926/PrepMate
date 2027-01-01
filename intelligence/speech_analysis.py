"""用录音的短时能量估计停顿，仅提供节奏参考，不判断发音。"""

import io
import re
import sys
import wave
from array import array
from math import sqrt


def measure(data: bytes, english: bool) -> dict:
    with wave.open(io.BytesIO(data), "rb") as wav:
        rate = wav.getframerate()
        if (wav.getnchannels() != 1 or wav.getsampwidth() != 2
                or not 8000 <= rate <= 48000 or wav.getnframes() > 300 * rate):
            raise ValueError("需要单声道 16 位 PCM WAV")
        samples = array("h", wav.readframes(wav.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        raise ValueError("没有录音内容")

    # 每 20 毫秒估计一次音量。去掉开头和结尾的静音，只统计句内长停顿。
    size = rate // 50
    levels = []
    for offset in range(0, len(samples), size):
        frame = samples[offset:offset + size]
        levels.append(sqrt(sum(x * x for x in frame) / len(frame)))
    threshold = max(8, sorted(levels)[int(len(levels) * 0.95)] * 0.12)
    active = [i for i, level in enumerate(levels) if level >= threshold]
    pauses = [
        {"start_s": round((a + 1) * size / rate, 2),
         "duration_s": round((b - a - 1) * size / rate, 2)}
        for a, b in zip(active, active[1:]) if (b - a - 1) * size >= 0.8 * rate
    ]
    return {
        "silent": not any(samples),
        "duration_s": round(len(samples) / rate, 3),
        "fluency_available": len(active) * size >= 0.2 * rate,
        "language": "en" if english else "zh",
        "pauses": pauses,
    }


def review(evidence: dict, answer: str, english: bool) -> list[str]:
    duration = evidence.get("duration_s", 0)
    if duration <= 0 or not evidence.get("fluency_available"):
        return []
    pauses = evidence.get("pauses") or []
    tips = [f"本次作答 {duration:.1f} 秒，检测到 {len(pauses)} 次约 0.8 秒以上的停顿。"]
    if english and duration >= 10:
        words = re.findall(r"[a-zA-Z]+(?:['-][a-zA-Z]+)*", answer)
        if words:
            tips.append(f"按转写文本估算，平均每分钟约 {round(len(words) * 60 / duration)} 个单词。")
    if pauses and isinstance(pauses[0], dict) and "start_s" in pauses[0]:
        tips.append(f"可以从第 {pauses[0]['start_s']:.1f} 秒附近回听，看看停顿是否落在意群之间。")
    return tips
