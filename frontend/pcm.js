class PCMRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const samples = inputs[0]?.[0];
    if (!samples?.length) return true;

    const buffer = new ArrayBuffer(samples.length * 2);
    const pcm = new DataView(buffer);
    for (let index = 0; index < samples.length; index++) {
      const sample = Math.max(-1, Math.min(1, samples[index]));
      pcm.setInt16(index * 2, sample * 32767, true);
    }
    this.port.postMessage(buffer, [buffer]);
    return true;
  }
}

registerProcessor("pcm-recorder", PCMRecorder);
