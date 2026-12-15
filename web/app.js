'use strict';
const $ = id => document.getElementById(id);
let activeId = null, activeChat = null, chats = [], busy = false, sending = false;

function node(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined) el.textContent = text;
  return el;
}
async function api(path, method = 'GET', data) {
  const options = { method, headers: { 'X-Retail-Client': 'local-ui' } };
  if (data !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(data); }
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || 'The request could not be completed.');
  return value;
}
function showError(error) { $('error-banner').textContent = error.message || String(error); $('error-banner').classList.remove('hidden'); }
function clearError() { $('error-banner').classList.add('hidden'); }
function syncComposer() { $('send').disabled = busy || sending || !$('question').value.trim(); $('question').placeholder = busy ? 'Your answer is on its way. Local models can take a moment…' : 'Ask a question about your retail data…'; }
function newChat() {
  activeId = null; activeChat = null; busy = false;
  $('chat-title').textContent = 'New conversation'; $('welcome').classList.remove('hidden'); $('messages').classList.add('hidden'); $('messages').replaceChildren();
  $('question').value = ''; $('mode').value = 'insights'; changeMode(); clearError(); renderSidebar(); syncComposer();
  $('sidebar').classList.remove('open'); $('options').classList.add('hidden'); $('question').focus();
}
async function refreshChats() { chats = await api('/api/chats'); renderSidebar(); }
function renderSidebar() {
  const root = $('chat-list'); root.replaceChildren(); $('chat-count').textContent = chats.length;
  const search = $('search').value.toLowerCase();
  const visible = chats.filter(chat => chat.title.toLowerCase().includes(search));
  if (!visible.length) root.append(node('div', 'empty-history', search ? 'No matching conversations.' : 'A little curiosity starts here.\nYour conversations will appear here.'));
  visible.forEach(chat => {
    const button = node('button', 'chat-item' + (chat.id === activeId ? ' active' : ''));
    button.title = chat.title; button.append(node('span', 'chat-symbol', chat.busy ? '◌' : '◫'), node('span', 'chat-name', chat.title));
    button.onclick = () => openChat(chat.id).catch(showError); root.append(button);
  });
}
async function openChat(id) {
  activeId = id; clearError(); $('sidebar').classList.remove('open'); $('options').classList.add('hidden');
  const chat = await api('/api/chats/' + id);
  if (activeId !== id) return;
  activeChat = chat; busy = chat.messages.some(m => ['queued','running'].includes(m.status));
  $('chat-title').textContent = chat.title; $('welcome').classList.add('hidden'); $('messages').classList.remove('hidden');
  renderMessages(chat); renderSidebar(); syncComposer();
}
function tableView(result) {
  const fragment = node('div');
  if (!result.rows.length) { fragment.append(node('p', 'table-note', 'No matching rows.')); return fragment; }
  const wrapper = node('div', 'table-wrap'), table = node('table'), head = node('thead'), tr = node('tr');
  result.columns.forEach(column => tr.append(node('th', '', column))); head.append(tr); table.append(head);
  const body = node('tbody');
  result.rows.forEach(row => { const r = node('tr'); row.forEach(value => r.append(node('td', '', value === null ? '—' : String(value)))); body.append(r); });
  table.append(body); wrapper.append(table); fragment.append(wrapper);
  fragment.append(node('p', 'table-note', `${result.returned_rows} rows returned${result.truncated ? ' · Results truncated' : ''}. Values retain their column units.`));
  return fragment;
}
function evidenceView(result, label) {
  const details = node('details', 'evidence'); details.append(node('summary', '', label || 'View source query & results'));
  const content = node('div', 'evidence-body');
  if (result.sql) content.append(node('pre', '', result.sql));
  if (result.parameters?.length) content.append(node('p', 'table-note', 'Parameters: ' + JSON.stringify(result.parameters)));
  content.append(tableView(result)); details.append(content); return details;
}
function renderMessages(chat) {
  const root = $('messages'); const scroll = $('scroll-area');
  const nearBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 160;
  root.replaceChildren();
  chat.messages.forEach(message => {
    const item = node('article', 'message ' + message.role + (message.status === 'error' ? ' error' : ''));
    item.append(node('div', 'avatar', message.role === 'user' ? 'N' : '✦'));
    const body = node('div', 'message-body'), meta = node('div', 'message-meta');
    meta.append(node('strong', '', message.role === 'user' ? 'You' : 'Retail Notebook'), node('time', '', new Date(message.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })));
    body.append(meta);
    if (['queued','running'].includes(message.status)) {
      const thinking = node('div', 'thinking'); for (let i=0;i<3;i++) thinking.append(node('i'));
      thinking.append(node('span', '', message.status === 'queued' ? 'Waiting for the local worker…' : (message.mode === 'explore' ? 'Working with your database…' : 'Finding a grounded answer…'))); body.append(thinking);
    } else body.append(node('div', 'message-content', message.content));
    const payload = message.payload || {};
    if (message.status === 'awaiting_approval') {
      const review = node('div', 'sql-review');
      review.append(node('h3', '', 'A query, ready for your review'), node('p', '', 'Nothing has run yet. Review the filters, units, and selected columns.'), node('pre', '', payload.sql), node('p', '', 'Model rationale (unverified): ' + payload.reason));
      const actions = node('div', 'review-actions');
      for (const [decision, label, cls] of [['approve','Approve & run','primary'],['decline','Decline','']]) {
        const button = node('button', cls, label); button.disabled = busy;
        button.onclick = async () => { button.disabled = true; try { await api('/api/messages/' + message.id + '/review', 'POST', { decision }); await openChat(chat.id); await refreshChats(); } catch (error) { showError(error); button.disabled = false; } };
        actions.append(button);
      }
      review.append(actions); body.append(review);
    }
    if (payload.result) { body.append(tableView(payload.result), evidenceView(payload.result, 'View approved SQL & source results')); }
    for (const trace of payload.tools || []) {
      if (trace.ok && trace.result) {
        if (trace.name === 'get_top_customers') body.append(tableView(trace.result));
        body.append(evidenceView(trace.result, 'Source · ' + trace.name.replaceAll('_', ' ')));
      }
    }
    if (message.status === 'error') {
      const retry = node('button', 'icon-button', '↻ Try again'); retry.disabled = busy;
      retry.onclick = () => { $('question').value = payload.question || ''; $('mode').value = message.mode; $('table').value = payload.table || 'staging_orders'; changeMode(); syncComposer(); $('question').focus(); };
      body.append(retry);
    }
    item.append(body); root.append(item);
  });
  if (nearBottom || chat.id !== root.dataset.chat) scroll.scrollTop = scroll.scrollHeight;
  root.dataset.chat = chat.id;
}
async function sendMessage(content, action = null) {
  if (sending || busy || !content.trim()) return;
  sending = true; syncComposer(); clearError();
  try {
    if (!activeId) { const chat = await api('/api/chats', 'POST', {}); activeId = chat.id; }
    await api('/api/chats/' + activeId + '/messages', 'POST', { content, mode: $('mode').value, table: $('table').value, action });
    $('question').value = ''; $('question').style.height = '35px';
    await openChat(activeId); await refreshChats(); $('scroll-area').scrollTop = $('scroll-area').scrollHeight;
  } catch (error) { showError(error); }
  finally { sending = false; syncComposer(); }
}
function changeMode() {
  const explore = $('mode').value === 'explore'; $('table').classList.toggle('hidden', !explore);
  $('mode-hint').textContent = explore ? 'You approve SQL before it runs' : 'Grounded in your database';
}
$('new-chat').onclick = newChat; $('search').oninput = renderSidebar; $('mode').onchange = changeMode;
$('composer').onsubmit = e => { e.preventDefault(); sendMessage($('question').value); };
$('question').oninput = () => { $('question').style.height = 'auto'; $('question').style.height = Math.min($('question').scrollHeight,140) + 'px'; syncComposer(); };
$('question').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendMessage($('question').value); } };
document.querySelectorAll('.suggestions button').forEach(button => { button.onclick = () => {
  const explore = button.dataset.action === 'explore'; $('mode').value = explore ? 'explore' : 'insights'; changeMode();
  sendMessage(button.dataset.question, explore ? null : button.dataset.action);
}; });
$('menu').onclick = () => $('sidebar').classList.toggle('open');
$('chat-options').onclick = () => { if (activeId) $('options').classList.toggle('hidden'); };
$('rename').onclick = async () => { const title = prompt('Conversation title', activeChat?.title || ''); if (!title?.trim()) return; try { await api('/api/chats/' + activeId + '/title','POST',{title}); await openChat(activeId); await refreshChats(); } catch(error) { showError(error); } };
$('delete').onclick = async () => { if (!activeId || !confirm('Delete this conversation and its messages from this device?')) return; try { await api('/api/chats/' + activeId,'DELETE'); newChat(); await refreshChats(); } catch(error) { showError(error); } };
$('export').onclick = () => { if (!activeChat) return; const blob = new Blob([JSON.stringify(activeChat,null,2)],{type:'application/json'}); const url=URL.createObjectURL(blob); const a=node('a'); a.href=url; a.download='retail-conversation-'+activeChat.id+'.json'; a.click(); URL.revokeObjectURL(url); $('options').classList.add('hidden'); };
document.addEventListener('keydown', e => { if (e.key === 'Escape') { $('options').classList.add('hidden'); $('sidebar').classList.remove('open'); } });
async function status() { try { const value=await api('/api/status'); const ok=value.database && value.model; $('status').replaceChildren(node('i','dot'+(ok?' green':'')),document.createTextNode(ok ? value.model_name+' · Ready' : !value.database ? 'Database offline · See README setup' : 'Ollama unavailable · Check local model')); const badge=document.querySelector('.data-badges>span'); badge.replaceChildren(node('i','dot'+(value.database?' green':'')), document.createTextNode(value.database ? 'PostgreSQL connected' : 'PostgreSQL offline')); } catch(error) { $('status').textContent='Local server unavailable'; } }
setInterval(async () => { if (activeId && busy && !sending) { try { await openChat(activeId); if (!busy) await refreshChats(); } catch(error) { showError(error); } } }, 2000);
setInterval(status, 30000);
newChat(); refreshChats().catch(showError); status();
