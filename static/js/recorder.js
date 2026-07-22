/* VoiceCapture —— 浏览器端录音模块。
 *
 * 用法（任务1 预留接口）：
 *   await VoiceCapture.start();        // 开始
 *   const wavBlob = await VoiceCapture.stop();  // 停止并转 WAV
 *   const wavBlob = await VoiceCapture.transcodeToWav(rawBlob);
 *
 * 状态机：idle -> recording -> processing -> idle
 * 通过 VoiceCapture.onStateChange(cb) 订阅。
 *
 * 浏览器侧重新编码：MediaRecorder 默认产出 webm/opus，Qwen3-ASR 不支持 webm。
 * 这里用 AudioContext.decodeAudioData + 手写 WAV 编码器，把任意输入转成
 * 16 kHz / 单声道 / 16-bit PCM WAV。
 */
(function (global) {
  'use strict';

  const TARGET_SR = 16000;
  const STATE = { IDLE: 'idle', RECORDING: 'recording', PROCESSING: 'processing' };

  const state = {
    phase: STATE.IDLE,
    mediaStream: null,
    mediaRecorder: null,
    chunks: [],
    startedAt: 0,
    listeners: new Set(),
  };

  function emit() {
    for (const cb of state.listeners) {
      try { cb(state.phase); } catch (_) {}
    }
  }

  function pickMimeType() {
    const candidates = [
      'audio/webm;codecs=opus',
      'audio/webm',
      'audio/ogg;codecs=opus',
      'audio/mp4',
    ];
    for (const m of candidates) {
      if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported(m)) {
        return m;
      }
    }
    return '';
  }

  async function start() {
    if (state.phase !== STATE.IDLE) {
      throw new Error(`VoiceCapture: cannot start while ${state.phase}`);
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('浏览器不支持 getUserMedia');
    }

    state.mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        sampleRate: TARGET_SR,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });

    const mimeType = pickMimeType();
    state.mediaRecorder = mimeType
      ? new MediaRecorder(state.mediaStream, { mimeType })
      : new MediaRecorder(state.mediaStream);

    state.chunks = [];
    state.mediaRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) state.chunks.push(ev.data);
    };
    state.mediaRecorder.start(250);
    state.startedAt = Date.now();
    state.phase = STATE.RECORDING;
    emit();
  }

  function _stopStream() {
    if (state.mediaStream) {
      for (const t of state.mediaStream.getTracks()) t.stop();
      state.mediaStream = null;
    }
  }

  function _recorderStop() {
    return new Promise((resolve, reject) => {
      const rec = state.mediaRecorder;
      if (!rec) return resolve();
      rec.onstop = () => resolve();
      rec.onerror = (ev) => reject(ev.error || new Error('MediaRecorder error'));
      try { rec.stop(); } catch (e) { reject(e); }
    });
  }

  async function stop() {
    if (state.phase !== STATE.RECORDING) {
      throw new Error(`VoiceCapture: not recording (phase=${state.phase})`);
    }
    state.phase = STATE.PROCESSING;
    emit();
    try {
      await _recorderStop();
      _stopStream();
      const mime = state.mediaRecorder ? state.mediaRecorder.mimeType : 'audio/webm';
      const blob = new Blob(state.chunks, { type: mime });
      state.chunks = [];
      state.mediaRecorder = null;
      return blob;
    } finally {
      state.phase = STATE.IDLE;
      emit();
    }
  }

  function cancel() {
    try {
      if (state.mediaRecorder && state.mediaRecorder.state !== 'inactive') {
        state.mediaRecorder.stop();
      }
    } catch (_) {}
    _stopStream();
    state.chunks = [];
    state.mediaRecorder = null;
    state.phase = STATE.IDLE;
    emit();
  }

  function isRecording() { return state.phase === STATE.RECORDING; }
  function isBusy() { return state.phase === STATE.PROCESSING; }
  function getState() { return state.phase; }
  function onStateChange(cb) {
    state.listeners.add(cb);
    return () => state.listeners.delete(cb);
  }

  /* ---------- WAV 重编码（任务1 任务3 共同约定） ---------- */

  function _floatToPCM16(input) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {
      let s = Math.max(-1, Math.min(1, input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }

  function _resampleTo16k(input, srcSr) {
    if (srcSr === TARGET_SR) return input;
    const ratio = TARGET_SR / srcSr;
    const outLen = Math.round(input.length * ratio);
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const t = i / ratio;
      const i0 = Math.floor(t);
      const i1 = Math.min(input.length - 1, i0 + 1);
      const frac = t - i0;
      out[i] = input[i0] * (1 - frac) + input[i1] * frac;
    }
    return out;
  }

  function _toMono(buf) {
    if (buf.numberOfChannels === 1) return buf.getChannelData(0);
    const len = buf.length;
    const out = new Float32Array(len);
    const ch0 = buf.getChannelData(0);
    const ch1 = buf.getChannelData(1);
    for (let i = 0; i < len; i++) out[i] = (ch0[i] + ch1[i]) * 0.5;
    return out;
  }

  function _encodeWav16kMono(float32) {
    const pcm = _floatToPCM16(float32);
    const dataLen = pcm.length * 2;
    const buf = new ArrayBuffer(44 + dataLen);
    const v = new DataView(buf);
    let p = 0;
    function ws(s) { for (let i = 0; i < s.length; i++) v.setUint8(p++, s.charCodeAt(i)); }
    function u32(n) { v.setUint32(p, n, true); p += 4; }
    function u16(n) { v.setUint16(p, n, true); p += 2; }
    ws('RIFF'); u32(36 + dataLen); ws('WAVE');
    ws('fmt '); u32(16); u16(1); u16(1); u32(TARGET_SR);
    u32(TARGET_SR * 2); u16(2); u16(16);
    ws('data'); u32(dataLen);
    for (let i = 0; i < pcm.length; i++) { v.setInt16(p, pcm[i], true); p += 2; }
    return new Blob([buf], { type: 'audio/wav' });
  }

  async function blobToWav16kMono(blob) {
    const arrayBuf = await blob.arrayBuffer();
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) throw new Error('AudioContext 不可用');
    const ctx = new Ctx({ sampleRate: TARGET_SR });
    let audioBuf;
    try {
      audioBuf = await ctx.decodeAudioData(arrayBuf.slice(0));
    } finally {
      try { await ctx.close(); } catch (_) {}
    }
    const mono = _toMono(audioBuf);
    const resampled = _resampleTo16k(mono, audioBuf.sampleRate);
    return _encodeWav16kMono(resampled);
  }

  async function transcodeToWav(blob) {
    state.phase = STATE.PROCESSING;
    emit();
    try {
      return await blobToWav16kMono(blob);
    } finally {
      state.phase = STATE.IDLE;
      emit();
    }
  }

  /* ---------- 对外 ---------- */

  global.VoiceCapture = {
    STATE,
    start,
    stop,
    cancel,
    isRecording,
    isBusy,
    getState,
    onStateChange,
    blobToWav16kMono,
    transcodeToWav,
  };
})(window);