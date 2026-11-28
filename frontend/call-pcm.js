class CallPCM extends AudioWorkletProcessor {
  process(inputs) {
    const samples = inputs[0]?.[0];
    if (!samples?.length) return true;
    const buffer = new ArrayBuffer(samples.length * 2);
    const view = new DataView(buffer);
    let energy = 0;
    for (let index = 0; index < samples.length; index++) {
      const sample = Math.max(-1, Math.min(1, samples[index]));
      energy += sample * sample;
      view.setInt16(index * 2, sample * 32767, true);
    }
    this.port.postMessage({ pcm: buffer, energy: Math.sqrt(energy / samples.length) }, [buffer]);
    return true;
  }
}
registerProcessor("call-pcm", CallPCM);
