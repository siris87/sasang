let currentUser = null;
let chpwId = null;
let isAdmin = false;
let _units = [];
let _provMinutes = 60;
let _selectedUnitId = null;
let _selectedStatus = null;
let _countdownTimer = null;
let _autoSaveTimer = null;
let _lastSaved = null;

(async () => {
  try {
    const res = await fetch('/api/auth/me');
    if (!res.ok) { window.location.href = '/login'; return; }
    currentUser = await res.json();
    isAdmin = currentUser.is_admin;
    document.getElementById('header-uname').textContent = currentUser.username;
    if (isAdmin) {
      document.getElementById('user-section').style.display = '';
      document.getElementById('admin-controls').style.display = 'flex';
      loadUsers();
    }
    await loadSettings();
    await loadGrid();
    startCountdownLoop();
    startAutoSave();
  } catch { window.location.href = '/login'; }
})();

async function doLogout() {
  await fetch('/api/auth/logout', { method: 'POST' });
  window.location.href = '/login';
}

// ── 설정 ──────────────────────────────────────────

async function loadSettings() {
  const res = await fetch('/api/apt/settings');
  if (!res.ok) return;
  const d = await res.json();
  _provMinutes = d.provisional_minutes;
  document.getElementById('pm-input').value = _provMinutes;
}

async function saveTimeout() {
  const v = parseInt(document.getElementById('pm-input').value);
  if (!v || v < 1) { showToast('1분 이상 입력하세요', 'error'); return; }
  const res = await fetch('/api/apt/settings', {
    method: 'PUT', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ provisional_minutes: v }),
  });
  if (res.ok) {
    _provMinutes = v;
    showToast(`가계약 제한시간 ${v}분으로 변경`, 'success');
    await loadGrid();
  }
}

// ── 그리드 ─────────────────────────────────────────

async function loadGrid() {
  const res = await fetch('/api/apt/units');
  if (!res.ok) return;
  _units = await res.json();
  renderStats();
  renderGrid();
}

function renderStats() {
  const total   = _units.length;
  const general = _units.filter(u => u.status === 'general_sale').length;
  const org     = total - general;
  const prov    = _units.filter(u => u.status === 'provisional').length;
  const cont    = _units.filter(u => u.status === 'contracted').length;
  const avail   = _units.filter(u => u.status === 'available').length;
  const rate    = org > 0 ? Math.round(cont / org * 100) : 0;

  document.getElementById('st-total').textContent  = total;
  document.getElementById('st-general').textContent = general;
  document.getElementById('st-org').textContent    = org;
  document.getElementById('st-prov').textContent   = prov;
  document.getElementById('st-cont').textContent   = cont;
  document.getElementById('st-avail').textContent  = avail;
  document.getElementById('rate-bar').style.width  = rate + '%';
  document.getElementById('rate-pct').textContent  = rate + '%';
}

function renderGrid() {
  const grid = document.getElementById('apt-grid');

  // 동별 그룹핑
  const buildings = {};
  for (const u of _units) {
    if (!buildings[u.building_name]) buildings[u.building_name] = {};
    if (!buildings[u.building_name][u.floor]) buildings[u.building_name][u.floor] = [];
    buildings[u.building_name][u.floor].push(u);
  }

  if (Object.keys(buildings).length === 0) {
    grid.innerHTML = `<div style="color:#9ca3af;font-size:.9rem;padding:2rem">
      ${isAdmin ? '동을 추가해 주세요 (우측 상단 "동 추가")' : '등록된 동이 없습니다'}
    </div>`;
    return;
  }

  grid.innerHTML = '';
  for (const bname of Object.keys(buildings).sort()) {
    const floors = buildings[bname];
    const sortedFloors = Object.keys(floors).map(Number).sort((a, b) => b - a);
    const maxPos = Math.max(...sortedFloors.flatMap(f => floors[f].map(u => u.unit_pos)));

    let rows = '';
    for (const floor of sortedFloors) {
      const units = floors[floor].sort((a, b) => a.unit_pos - b.unit_pos);
      let cells = '';
      for (const u of units) {
        const cls = statusClass(u.status);
        const cd = countdownHtml(u);
        const locked = u.status === 'general_sale' && !isAdmin;
        cells += `<td class="unit-cell ${cls}${locked ? ' cell-locked' : ''}" onclick="openUnit(${u.id})"
          title="${locked ? '일반분양 (관리자만 변경)' : esc(u.note || u.label)}">
          ${isAdmin ? `<button class="cell-del-btn" onclick="event.stopPropagation();deleteUnit(${u.id})">✕</button>` : ''}
          <div class="unit-label">${esc(u.label)}</div>
          ${cd ? `<div class="unit-cd" id="cd-${u.id}">${cd}</div>` : ''}
          ${locked ? '<div class="unit-lock">🔒</div>' : ''}
        </td>`;
      }
      rows += `<tr><th class="floor-th">${floor}F</th>${cells}</tr>`;
    }

    // 열 헤더
    const firstFloor = floors[sortedFloors[0]].sort((a, b) => a.unit_pos - b.unit_pos);
    let hcells = '<th class="floor-th"></th>';
    for (const u of firstFloor) hcells += `<th class="col-th">${u.unit_pos}호</th>`;

    grid.innerHTML += `
      <div class="building-card">
        <div class="building-title">
          ${esc(bname)}
          ${isAdmin ? `<button class="btn danger sm" style="float:right;margin-top:-.1rem" onclick="deleteBuilding(${getBuildingId(bname)})">삭제</button>` : ''}
        </div>
        <div style="overflow-x:auto">
          <table class="unit-table">
            <thead><tr>${hcells}</tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>`;
  }
}

function getBuildingId(name) {
  const u = _units.find(u => u.building_name === name);
  return u ? u.building_id : 0;
}

function statusClass(status) {
  return { available: 'st-available', provisional: 'st-provisional', contracted: 'st-contracted', general_sale: 'st-general' }[status] || '';
}

function countdownHtml(u) {
  if (u.status !== 'provisional' || !u.provisional_at) return '';
  const exp = new Date(u.provisional_at).getTime() + _provMinutes * 60000;
  const rem = Math.max(0, Math.floor((exp - Date.now()) / 1000));
  if (rem === 0) return '만료';
  const m = Math.floor(rem / 60);
  const s = rem % 60;
  return `${m}분 ${s < 10 ? '0' : ''}${s}초`;
}

function startCountdownLoop() {
  if (_countdownTimer) clearInterval(_countdownTimer);
  _countdownTimer = setInterval(() => {
    let needReload = false;
    for (const u of _units) {
      if (u.status !== 'provisional' || !u.provisional_at) continue;
      const el = document.getElementById(`cd-${u.id}`);
      if (!el) continue;
      const exp = new Date(u.provisional_at).getTime() + _provMinutes * 60000;
      const rem = Math.max(0, Math.floor((exp - Date.now()) / 1000));
      if (rem === 0) {
        needReload = true;
      } else {
        const m = Math.floor(rem / 60);
        const s = rem % 60;
        el.textContent = `${m}분 ${s < 10 ? '0' : ''}${s}초`;
      }
    }
    if (needReload) loadGrid();
  }, 1000);
}

// ── 세대 추가/삭제 ────────────────────────────────

async function deleteUnit(id) {
  const u = _units.find(u => u.id === id);
  if (!u) return;
  if (!confirm(`${u.building_name} ${u.label} 세대를 삭제하시겠습니까?`)) return;
  const res = await fetch(`/api/apt/units/${id}`, { method: 'DELETE' });
  if (res.ok) {
    _units = _units.filter(u => u.id !== id);
    renderStats();
    renderGrid();
    showToast('세대 삭제됨', 'success');
  }
}

async function openAddUnit() {
  const res = await fetch('/api/apt/buildings');
  if (!res.ok) return;
  const buildings = await res.json();
  if (!buildings.length) { showToast('먼저 동을 추가하세요', 'error'); return; }
  const sel = document.getElementById('au-building');
  sel.innerHTML = buildings.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join('');
  document.getElementById('au-floor').value = '';
  document.getElementById('au-label').value = '';
  document.getElementById('modal-add-unit').classList.remove('hidden');
  setTimeout(() => document.getElementById('au-floor').focus(), 50);
}
function closeAddUnit() { document.getElementById('modal-add-unit').classList.add('hidden'); }

async function saveAddUnit() {
  const building_id = parseInt(document.getElementById('au-building').value);
  const floor = parseInt(document.getElementById('au-floor').value);
  const label = document.getElementById('au-label').value.trim();
  if (!floor || !label) { showToast('층과 호수를 입력하세요', 'error'); return; }
  const res = await fetch('/api/apt/units', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ building_id, floor, label }),
  });
  if (res.ok) {
    const unit = await res.json();
    _units.push(unit);
    closeAddUnit();
    renderStats();
    renderGrid();
    showToast(`${label} 추가됨`, 'success');
  } else {
    const d = await res.json();
    showToast(d.detail || '오류', 'error');
  }
}

// ── 동 추가/삭제 ──────────────────────────────────

function openAddBuilding() {
  document.getElementById('b-name').value = '';
  document.getElementById('b-floors').value = '';
  document.getElementById('b-upf').value = '';
  document.getElementById('modal-building').classList.remove('hidden');
  setTimeout(() => document.getElementById('b-name').focus(), 50);
}
function closeAddBuilding() { document.getElementById('modal-building').classList.add('hidden'); }

async function saveBuilding() {
  const name   = document.getElementById('b-name').value.trim();
  const floors = parseInt(document.getElementById('b-floors').value);
  const upf    = parseInt(document.getElementById('b-upf').value);
  if (!name || !floors || !upf) { showToast('모든 항목을 입력하세요', 'error'); return; }
  const res = await fetch('/api/apt/buildings', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ name, floors, units_per_floor: upf }),
  });
  if (res.ok) {
    closeAddBuilding();
    showToast(`${name} 추가됨`, 'success');
    await loadGrid();
  } else {
    const d = await res.json();
    showToast(d.detail || '오류', 'error');
  }
}

async function deleteBuilding(id) {
  if (!confirm('이 동의 모든 세대 정보가 삭제됩니다. 계속할까요?')) return;
  const res = await fetch(`/api/apt/buildings/${id}`, { method: 'DELETE' });
  if (res.ok) { showToast('삭제됨', 'success'); await loadGrid(); }
}

// ── 세대 상태 변경 ────────────────────────────────

function openUnit(id) {
  const u = _units.find(u => u.id === id);
  if (!u) return;
  if (u.status === 'general_sale' && !isAdmin) {
    showToast('일반분양 세대는 관리자만 변경할 수 있습니다', 'error');
    return;
  }
  _selectedUnitId = id;
  _selectedStatus = u.status;
  document.getElementById('unit-modal-title').textContent = `${u.building_name} ${u.label}`;
  document.getElementById('unit-note').value = u.note || '';
  // 비관리자는 일반분양 버튼 숨김
  document.querySelector('.status-btn[data-s="general_sale"]').style.display = isAdmin ? '' : 'none';
  document.querySelectorAll('.status-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.s === u.status);
  });
  document.getElementById('modal-unit').classList.remove('hidden');
}
function closeUnit() { document.getElementById('modal-unit').classList.add('hidden'); }

function selectStatus(s) {
  _selectedStatus = s;
  document.querySelectorAll('.status-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.s === s);
  });
}

async function saveUnit() {
  if (!_selectedStatus) return;
  const note = document.getElementById('unit-note').value;
  const res = await fetch(`/api/apt/units/${_selectedUnitId}`, {
    method: 'PUT', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ status: _selectedStatus, note }),
  });
  if (res.ok) {
    const updated = await res.json();
    const idx = _units.findIndex(u => u.id === _selectedUnitId);
    if (idx >= 0) _units[idx] = updated;
    renderStats();
    renderGrid();
    closeUnit();
    showToast('저장됨', 'success');
  }
}

// ── 사용자 관리 ────────────────────────────────────

async function loadUsers() {
  const res = await fetch('/api/auth/users');
  if (!res.ok) return;
  const users = await res.json();
  document.getElementById('user-list').innerHTML = users.map(u => `
    <div style="display:flex;align-items:center;gap:.45rem;padding:.35rem 0;border-bottom:1px solid #f3f4f6">
      <span style="flex:1;font-size:.88rem;font-weight:600">${esc(u.username)}</span>
      <span class="role-pill ${u.is_admin ? 'pill-admin' : 'pill-normal'}">${u.is_admin ? '관리자' : '일반'}</span>
      <button class="btn ghost sm" onclick="openChpw(${u.id})">비번변경</button>
      ${currentUser.username !== u.username
        ? `<button class="btn danger sm" onclick="delUser(${u.id},'${esc(u.username)}')">삭제</button>`
        : ''}
    </div>`).join('');
}

async function createUser() {
  const username = document.getElementById('nu').value.trim();
  const password = document.getElementById('np').value;
  const is_admin = document.getElementById('na').checked;
  if (!username || !password) { showToast('아이디와 비밀번호를 입력하세요', 'error'); return; }
  const res = await fetch('/api/auth/users', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ username, password, is_admin }),
  });
  if (res.ok) {
    document.getElementById('nu').value = '';
    document.getElementById('np').value = '';
    document.getElementById('na').checked = false;
    showToast(`${username} 추가됨`, 'success');
    loadUsers();
  } else {
    const d = await res.json();
    showToast(d.detail || '오류', 'error');
  }
}

async function delUser(id, name) {
  if (!confirm(`${name} 계정을 삭제하시겠습니까?`)) return;
  const res = await fetch(`/api/auth/users/${id}`, { method: 'DELETE' });
  if (res.ok) { showToast('삭제됨', 'success'); loadUsers(); }
}

function openChpw(id) {
  chpwId = id;
  document.getElementById('chpw-val').value = '';
  document.getElementById('modal-chpw').classList.remove('hidden');
  setTimeout(() => document.getElementById('chpw-val').focus(), 50);
}
function closeChpw() { document.getElementById('modal-chpw').classList.add('hidden'); }

async function saveChpw() {
  const pw = document.getElementById('chpw-val').value;
  if (!pw) { showToast('비밀번호를 입력하세요', 'error'); return; }
  const res = await fetch(`/api/auth/users/${chpwId}/password`, {
    method: 'PUT', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ new_password: pw }),
  });
  if (res.ok) { closeChpw(); showToast('비밀번호 변경됨', 'success'); }
}

// ── 저장 / 자동저장 ───────────────────────────────

async function downloadExport() {
  try {
    const res = await fetch('/api/apt/export');
    if (!res.ok) { showToast('저장 오류', 'error'); return; }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const ts = new Date().toISOString().slice(0,16).replace('T','_').replace(':','');
    a.download = `분양현황_${ts}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    _lastSaved = new Date();
    updateSaveLabel();
    showToast('저장 완료', 'success');
  } catch { showToast('저장 오류', 'error'); }
}

function startAutoSave() {
  if (_autoSaveTimer) clearInterval(_autoSaveTimer);
  // 10분마다 자동으로 Excel 다운로드 (백그라운드 DB 백업은 서버에서 별도 실행)
  _autoSaveTimer = setInterval(async () => {
    await downloadExport();
  }, 10 * 60 * 1000);
  // 1분마다 라벨 갱신
  setInterval(updateSaveLabel, 60000);
}

function updateSaveLabel() {
  const el = document.getElementById('autosave-label');
  if (!el) return;
  if (!_lastSaved) {
    el.textContent = '자동저장: 10분마다';
    return;
  }
  const diff = Math.floor((Date.now() - _lastSaved.getTime()) / 60000);
  el.textContent = diff === 0 ? '방금 저장됨' : `${diff}분 전 저장`;
}

// ── 유틸 ──────────────────────────────────────────

function esc(s) {
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
    .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

let _toastTimer;
function showToast(msg, type = '') {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = `toast ${type} show`;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => t.classList.remove('show'), 2500);
}
