// Web Audio 已按录音上下文的采样率混合为单声道。只采集，不把麦克风回送到扬声器。
class PcmRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel?.length) return true

    // 保留原始精度，待整段录音结束后再调节音量并量化成 16 位。
    const pcm = channel.slice()
    this.port.postMessage(pcm, [pcm.buffer])
    return true
  }
}

registerProcessor('prepmate-pcm', PcmRecorder)
