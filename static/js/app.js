/* app.js —— 主交互逻辑：含对话管理 */
(function () {
  'use strict';

  // ----- DOM refs -----
  const btn = document.getElementById('recordBtn');
  const icon = document.getElementById('recordIcon');
  const hint = document.getElementById('hint');
  const chatLog = document.getElementById('chatLog');
  const player = document.getElementById('player');
  const statusPill = document.getElementById('statusPill');
  const statusText = document.getElementById('statusText');
  const toast = document.getElementById('toast');
  const convSelect = document.getElementById('convSelect');
  const newConvBtn = document.getElementById('newConvBtn');
  const deleteConvBtn = document.getElementById('deleteConvBtn');

  const LS_CONV_KEY = 'newproject_current_conversation_id';

  const HINTS = {
    idle: '点击开始说话',
    recording: '正在录音…再次点击结束',
    recognizing: '识别中…',
    thinking: 'AI 思考中…',
    synthesizing: '合成语音中…',
    playing: '播放中…',
  };

  // ----- Conversation state -----
  let currentConvId = localStorage.getItem(LS_CONV_KEY) || '';
  /** @type {{id:string,title:string,created_at:number,updated_at:number,message_count:number}[]} */
  let conversations = [];

  function setHint(phase) {
    hint.textContent = HINTS[phase] || '';
    statusPill.dataset.state = phase === 'idle' ? '' : phase;
    statusText.textContent = ({
      idle: '就绪',
      recording: '录音中',
      recognizing: '识别中',
      thinking: 'AI 思考',
      synthesizing: '合成中',
      playing: '播放中',
    })[phase] || phase;
  }

  function showToast(msg, ms = 3500) {
    toast.textContent = msg;
    toast.hidden = false;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => { toast.hidden = true; }, ms);
  }

  function addBubble(role, text) {
    const div = document.createElement('div');
    div.className = `bubble ${role}`;
    div.textContent = text;
    chatLog.appendChild(div);
    chatLog.scrollTop = chatLog.scrollHeight;
    return div;
  }

  function clearBubbles() {
    chatLog.innerHTML = '';
    addBubble('system', '点击下方按钮开始说话；说完再按一次结束录音。');
  }

  // Backend percent-encodes header values (HTTP/1 requires latin-1 only).
  function decodeHeader(value) {
    if (!value) return '';
    try { return decodeURIComponent(value); } catch (_) { return value; }
  }

  function persistConvId(id) {
    currentConvId = id || '';
    if (currentConvId) localStorage.setItem(LS_CONV_KEY, currentConvId);
    else localStorage.removeItem(LS_CONV_KEY);
    deleteConvBtn.disabled = !currentConvId;
  }

  function refreshConvSelect() {
    // Preserve currently-selected value
    const prev = currentConvId;
    convSelect.innerHTML = '';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '— 新建对话 —';
    convSelect.appendChild(placeholder);
    for (const c of conversations) {
      const opt = document.createElement('option');
      opt.value = c.id;
      opt.textContent = `${c.title}  (${c.message_count})`;
      convSelect.appendChild(opt);
    }
    convSelect.value = prev || '';
  }

  async function loadConversationList() {
    try {
      const r = await fetch('/api/conversations', { cache: 'no-store' });
      if (!r.ok) {
        conversations = [];
        refreshConvSelect();
        return;
      }
      conversations = await r.json();
      refreshConvSelect();
    } catch (e) {
      console.warn('loadConversationList failed:', e);
    }
  }

  async function loadConversationMessages(id) {
    if (!id) {
      clearBubbles();
      return;
    }
    try {
      const r = await fetch(`/api/conversations/${encodeURIComponent(id)}/messages`, { cache: 'no-store' });
      if (!r.ok) {
        clearBubbles();
        addBubble('error', `无法加载对话 ${id}: HTTP ${r.status}`);
        return;
      }
      const messages = await r.json();
      chatLog.innerHTML = '';
      for (const m of messages) {
        if (m.role === 'user') addBubble('user', m.content);
        else if (m.role === 'assistant') addBubble('ai', m.content);
        else if (m.role === 'system') addBubble('system', m.content);
      }
      chatLog.scrollTop = chatLog.scrollHeight;
    } catch (e) {
      console.warn('loadConversationMessages failed:', e);
    }
  }

  function startNewConversation() {
    persistConvId('');
    convSelect.value = '';
    deleteConvBtn.disabled = true;
    clearBubbles();
    setHint('idle');
  }

  async function deleteCurrentConversation() {
    if (!currentConvId) return;
    if (!confirm(`删除当前对话？该操作不可撤销。`)) return;
    try {
      const r = await fetch(`/api/conversations/${encodeURIComponent(currentConvId)}`, { method: 'DELETE' });
      if (!r.ok) {
        showToast(`删除失败: HTTP ${r.status}`);
        return;
      }
    } catch (e) {
      showToast(`删除失败: ${e.message}`);
      return;
    }
    startNewConversation();
    await loadConversationList();
    showToast('已删除');
  }

  async function selectConversation(id) {
    if (!id) {
      startNewConversation();
      return;
    }
    persistConvId(id);
    deleteConvBtn.disabled = false;
    await loadConversationMessages(id);
  }

  // ----- /chat -----

  async function sendChat(wavBlob) {
    const fd = new FormData();
    fd.append('audio', wavBlob, 'user.wav');

    const headers = {};
    if (currentConvId) headers['X-Conversation-Id'] = currentConvId;

    const resp = await fetch('/chat', { method: 'POST', body: fd, headers });
    if (!resp.ok) {
      let detail = `${resp.status}`;
      try {
        const j = await resp.json();
        if (j && j.detail) detail += ` ${j.detail}`;
      } catch (_) {}
      throw new Error(detail);
    }
    const userText = decodeHeader(resp.headers.get('X-User-Text'));
    const replyText = decodeHeader(resp.headers.get('X-Reply-Text'));
    const newCid = decodeHeader(resp.headers.get('X-Conversation-Id'));
    const wav = await resp.blob();
    return { userText, replyText, wav, newCid };
  }

  let busy = false;

  async function onRecordClick() {
    if (busy) return;
    try {
      if (!VoiceCapture.isRecording()) {
        await VoiceCapture.start();
        btn.classList.add('recording');
        icon.textContent = '⏹';
        setHint('recording');
      } else {
        busy = true;
        btn.disabled = true;
        const rawBlob = await VoiceCapture.stop();
        btn.classList.remove('recording');
        icon.textContent = '🎤';

        setHint('recognizing');
        const wavBlob = await VoiceCapture.transcodeToWav(rawBlob);

        setHint('thinking');
        const { userText, replyText, wav, newCid } = await sendChat(wavBlob);

        // First bubble of this turn goes BEFORE the system intro
        // (clear the system placeholder if still there)
        if (chatLog.firstElementChild && chatLog.firstElementChild.classList.contains('system')) {
          chatLog.innerHTML = '';
        }
        if (userText) addBubble('user', userText);
        if (replyText) addBubble('ai', replyText);

        // Update conversation id if backend assigned a new one
        if (newCid && newCid !== currentConvId) {
          persistConvId(newCid);
        }

        // Refresh list so the new conversation shows up at top
        await loadConversationList();

        setHint('playing');
        const url = URL.createObjectURL(wav);
        player.src = url;
        player.onended = () => { URL.revokeObjectURL(url); setHint('idle'); };
        await player.play().catch((e) => { showToast('自动播放被阻止：' + e.message); setHint('idle'); });

        btn.disabled = false;
        busy = false;
      }
    } catch (e) {
      console.error(e);
      addBubble('error', '出错了：' + e.message);
      showToast('出错了：' + e.message);
      btn.classList.remove('recording');
      icon.textContent = '🎤';
      btn.disabled = false;
      busy = false;
      setHint('idle');
    }
  }

  // ----- Event wiring -----

  btn.addEventListener('click', onRecordClick);

  newConvBtn.addEventListener('click', () => {
    startNewConversation();
    showToast('已新建对话（请开始说话）');
  });

  deleteConvBtn.addEventListener('click', deleteCurrentConversation);

  convSelect.addEventListener('change', () => {
    selectConversation(convSelect.value);
  });

  VoiceCapture.onStateChange((phase) => {
    if (phase === VoiceCapture.STATE.RECORDING) {
      btn.classList.add('recording');
      icon.textContent = '⏹';
      setHint('recording');
    } else if (phase === VoiceCapture.STATE.IDLE && !busy) {
      btn.classList.remove('recording');
      icon.textContent = '🎤';
      setHint('idle');
    }
  });

  // ----- Bootstrap -----
  (async () => {
    setHint('idle');
    deleteConvBtn.disabled = !currentConvId;
    await loadConversationList();
    if (currentConvId) {
      // Verify the saved id still exists; if not, treat as new.
      const exists = conversations.some((c) => c.id === currentConvId);
      if (exists) {
        convSelect.value = currentConvId;
        await loadConversationMessages(currentConvId);
      } else {
        // Saved id not found on server; fall back to most recent or new
        if (conversations.length > 0) {
          await selectConversation(conversations[0].id);
        } else {
          startNewConversation();
        }
      }
    } else if (conversations.length > 0) {
      // No saved id but server has conversations; auto-load the most recent.
      await selectConversation(conversations[0].id);
    }
  })();
})();