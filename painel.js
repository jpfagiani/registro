
const byId = id => document.getElementById(id);
let account = null;
const tabKey = 'painel-registros-sessao-da-aba';
let tabToken = '';
try { tabToken = sessionStorage.getItem(tabKey) || ''; } catch {}
function setTabToken(value) {
 tabToken = value;
 try {
  if (value) sessionStorage.setItem(tabKey, value);
  else sessionStorage.removeItem(tabKey);
 } catch {}
}
function sessionHeaders() {
 return tabToken ? {'X-Painel-Tab':tabToken} : {};
}
const loginForm = byId('login-form');
const loginUser = byId('login-user');
const loginPassword = byId('login-password');
const loginToggle = byId('login-toggle');
const loginError = byId('login-error');
function showPassword(visible) {
 loginPassword.type = visible ? 'text' : 'password';
 loginToggle.textContent = visible ? 'Ocultar' : 'Mostrar';
 loginToggle.setAttribute('aria-pressed', String(visible));
}
function setLoginView(signedIn) {
 byId('login-screen').hidden = signedIn;
 byId('panel-header').hidden = !signedIn;
 byId('panel-main').hidden = !signedIn;
 if (signedIn) byId('lookup').focus();
 else loginUser.focus();
}
loginToggle.onclick = () => showPassword(loginPassword.type === 'password');
loginForm.oninput = () => { loginError.textContent = ''; };

class RequestError extends Error {
 constructor(message, status) { super(message); this.status = status; }
}
async function api(path, payload) {

 const requestToken = tabToken;
 const headers = {'X-Painel-Request':'1', ...sessionHeaders()};
 const multipart = payload instanceof FormData;
 if (!multipart) headers['Content-Type'] = 'application/json';
 const options = payload === undefined ? {headers} : {
  method:'POST', headers, body:multipart ? payload : JSON.stringify(payload)
 };
 const response = await fetch('/api/' + path, options);
 const data = await response.json().catch(() => ({}));
 if (path !== 'login' && requestToken !== tabToken) throw new RequestError('Sessão encerrada.', 401);
 if (!response.ok) {
  if (response.status === 401 && path !== 'login' && account) {
   leavePanel();
   loginError.textContent = data.error || 'Sessão encerrada. Entre novamente.';
  }
  throw new RequestError(data.error || (response.status === 413 ? 'O volume máximo foi excedido. Reduza o lote ou aplique filtros.' : response.status === 429 ? 'Aguarde antes de tentar entrar novamente.' : 'Não foi possível concluir a operação.'), response.status);
 }
 return data;
}
const idleLimit = 5 * 60 * 1000;
const activityInterval = 10 * 1000;
let lastUserActivity = 0;
let lastActivitySent = 0;
let idleTimer;
let activityTimer;
function clearIdleTimers() {
 clearTimeout(idleTimer);
 clearTimeout(activityTimer);
 idleTimer = activityTimer = undefined;
}
function closeIdleSession() {
 if (!account) return;
 const headers = {'Content-Type':'application/json','X-Painel-Request':'1',...sessionHeaders()};
 fetch('/api/logout', {method:'POST', headers, body:JSON.stringify({reason:'idle'}), keepalive:true}).catch(() => {});
 leavePanel();
 loginError.textContent = 'Sessão encerrada após 5 minutos de inatividade. Entre novamente.';
}
function checkIdleTime() {
 if (!account) return false;
 const remaining = idleLimit - (Date.now() - lastUserActivity);
 clearTimeout(idleTimer);
 if (remaining <= 0) {
  closeIdleSession();
  return false;
 }
 idleTimer = setTimeout(checkIdleTime, remaining);
 return true;
}
function sendRecentActivity() {
 activityTimer = undefined;
 if (!checkIdleTime()) return;
 lastActivitySent = Date.now();
 api('session/activity', {}).catch(() => {});
}
function trackUserActivity(event) {
 if (!event.isTrusted || !account || !checkIdleTime()) return;
 lastUserActivity = Date.now();
 checkIdleTime();
 if (activityTimer === undefined) {
  activityTimer = setTimeout(sendRecentActivity, Math.max(0, activityInterval - (lastUserActivity - lastActivitySent)));
 }
}
for (const event of ['pointerdown','keydown','input','wheel','touchstart']) {
 document.addEventListener(event, trackUserActivity, {capture:true,passive:true});
}
document.addEventListener('visibilitychange', () => {
 if (document.visibilityState === 'visible') checkIdleTime();
});
window.addEventListener('pageshow', checkIdleTime);

const roleLabel = role => ({admin:'Administrador', editor:'Editor', consulta:'Consulta'})[role];
const recordControls = ['home-new','home-import','home-import-photos','home-excel','home-pdf','table-import','table-import-photos','new','table-export','profile-edit','profile-export','profile-print'];
function applyRole() {
 const isAdmin = account?.role === 'admin';
 byId('manage-users').hidden = byId('audit-open').hidden = byId('backup-open').hidden = byId('selection-management').hidden = !isAdmin;
 byId('excel-select-column').hidden = byId('excel-count').hidden = !canContribute();
 for (const id of recordControls) byId(id).hidden = !canContribute();
 byId('user-badge').textContent = account ? account.username + ' · ' + roleLabel(account.role) : '';
}
async function enterPanel(user) {
 account = user;
 clearIdleTimers();
 lastUserActivity = lastActivitySent = Date.now();
 checkIdleTime();
 loginForm.reset();
 showPassword(false);
 loginError.textContent = '';
 applyRole();
 setLoginView(true);
}
function leavePanel() {
 clearIdleTimers();
 setTabToken('');
 account = null;
 tableSequence++; lookupSequence++; rows.replaceChildren();
 resetExcelSelection();
 for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
 clearPhotos();
 form.reset();
 byId('editor-incidents-list').replaceChildren();
 editing = null;
 resetImport();
 byId('profile-name').textContent = '';
 byId('profile-registration').textContent = '';
 byId('profile-fields').replaceChildren();
 byId('profile-summary-fields').replaceChildren();
 for (const id of ['profile-incidents','profile-edit','profile-export','profile-print','profile-export-xlsx','profile-export-pdf']) byId(id).onclick = null;
 lookup.value = '';
 search.value = locationFilter.value = group.value = '';
 stateFilter.value = 'todos';
 clearLookupResults();
 byId('report-records').replaceChildren();
 byId('status').hidden = byId('home-status').hidden = true;
 applyRole();
 showHome();
 setLoginView(false);
}
loginForm.onsubmit = async event => {
 event.preventDefault();
 const button = loginForm.querySelector('button[type="submit"]');
 button.disabled = true;
 try {
  const {tab_token:token, ...user} = await api('login', {username:loginUser.value, password:loginPassword.value});
  setTabToken(token);
  await enterPanel(user);
 } catch (error) {
  loginError.textContent = error.message;
  loginPassword.value = '';
  loginPassword.focus();
 } finally {
  button.disabled = false;
 }
};
byId('sign-out').onclick = async () => {
 try {
  await api('logout', {});
  setTabToken('');
  window.location.replace('/');
 } catch (error) {
  if (error.status !== 401) displayError(error);
 }
};
const auditDialog = byId('audit-dialog');
const auditActor = byId('audit-actor');
const auditAction = byId('audit-action');
const auditRows = byId('audit-rows');
const auditStatus = byId('audit-status');
const auditPrev = byId('audit-prev');
const auditNext = byId('audit-next');
const auditLabels = {
 'session.login':'Entrou no sistema','session.logout':'Saiu do sistema',
 'session.idle':'Sessão encerrada por inatividade','session.expired':'Sessão expirada',
 'record.searched':'Pesquisou fichas','record.listed':'Listou fichas','record.viewed':'Abriu ficha',
 'record.created':'Cadastrou ficha','record.updated':'Editou ficha','record.imported':'Importou fichas',
 'record.inativar':'Inativou ficha','record.reativar':'Reativou ficha','record.excluir':'Excluiu ficha',
 'record.note_added':'Adicionou anotação','photo.viewed':'Abriu imagem','photo.added':'Adicionou imagem',
 'photo.updated':'Editou imagem','photo.deleted':'Excluiu imagem','photo.imported':'Importou imagem',
 'photo.classified':'Classificou tatuagem','export.xlsx':'Exportou Excel','export.csv':'Exportou CSV',
 'export.pdf':'Gerou relatório PDF','backup.download':'Baixou backup','backup.restore':'Restaurou backup',
 'user.created':'Criou usuário','user.role':'Alterou perfil','user.disable':'Desativou usuário',
 'user.enable':'Reativou usuário','user.password':'Redefiniu senha','user.revoke':'Revogou sessões'
};
const auditLabel = action => Object.hasOwn(auditLabels, action) ? auditLabels[action] : action;
let auditPage = 1, auditSequence = 0;
function auditDetails(event) {
 if (!event.target) return '—';
 try {
  const data = JSON.parse(event.target);
  if (data && typeof data === 'object' && typeof data.count === 'number') {
   const parts = [data.count + ' registro(s)'];
   if (data.page) parts.push('Página ' + data.page);
   if (data.key) parts.push('Matrícula ' + data.key);
   if (data.selected) parts.push('Seleção da tabela');
   if (data.filtered) parts.push('Com filtros');
   return parts.join(' · ');
  }
 } catch {}
 return event.target;
}
function setAuditOptions(select, values, initialLabel, label = value => value) {
 const prior = select.value;
 select.replaceChildren(new Option(initialLabel, ''), ...values.map(value => new Option(label(value), value)));
 if (values.includes(prior)) select.value = prior;
}
async function showAudit(page = 1, options = false) {
 const sequence = ++auditSequence;
 auditStatus.textContent = 'Carregando auditoria…';
 auditPrev.disabled = auditNext.disabled = true;
 try {
  const result = await api('audit?' + new URLSearchParams({
   usuario:auditActor.value, acao:auditAction.value, page, options:options ? '1' : '0'
  }));
  if (sequence !== auditSequence || !auditDialog.open) return;
  if (options) {
   setAuditOptions(auditActor,result.usuarios,'Todos');
   setAuditOptions(auditAction,result.acoes,'Todas',auditLabel);
  }
  auditPage = result.page;
  auditRows.replaceChildren();
  for (const event of result.items) {
   const row = auditRows.insertRow();
   for (const value of [savedDate(event.created_at),event.actor,auditLabel(event.action),auditDetails(event)]) {
    row.insertCell().textContent = value;
   }
  }
  auditStatus.textContent = result.total ? result.total + ' evento(s) · Página ' + result.page : 'Nenhum evento encontrado.';
  auditPrev.disabled = result.page <= 1;
  auditNext.disabled = result.page * result.size >= result.total;
 } catch (error) {
  if (sequence === auditSequence && auditDialog.open) {
   auditRows.replaceChildren();
   auditStatus.textContent = error.message;
  }
 }
}
byId('audit-open').onclick = () => {
 if (account?.role !== 'admin') return;
 auditActor.value = auditAction.value = '';
 auditRows.replaceChildren();
 auditDialog.showModal();
 showAudit(1,true);
};
auditActor.onchange = auditAction.onchange = () => showAudit();
auditPrev.onclick = () => showAudit(auditPage - 1);
auditNext.onclick = () => showAudit(auditPage + 1);
auditDialog.addEventListener('close', () => { auditSequence++; auditRows.replaceChildren(); });
const usersDialog = byId('users-dialog');
const usersStatus = byId('users-status');
const userForm = byId('user-form');
async function loadUsers() {
 const users = await api('users');
 fillList('users-list', users.map(user => user.username + ' · ' + roleLabel(user.role) + (user.active ? '' : ' · Desativada')));
 const select = manageForm.elements.namedItem('username');
 const prior = select.value;
 select.replaceChildren(...users.map(user => new Option(user.username, user.username)));
 if (users.some(user => user.username === prior)) select.value = prior;
}
byId('manage-users').onclick = async () => {
 userForm.reset();
 usersStatus.textContent = '';
 byId('users-list').replaceChildren();
 usersDialog.showModal();
 try { await loadUsers(); }
 catch (error) { usersStatus.textContent = error.message; }
};
userForm.onsubmit = async event => {
 event.preventDefault();
 const button = userForm.querySelector('button');
 button.disabled = true;
 try {
  const user = await api('users', Object.fromEntries(new FormData(userForm)));
  userForm.reset();
  try {
   await loadUsers();
   usersStatus.textContent = 'Usuário criado: ' + user.username + '.';
  } catch {
   usersStatus.textContent = 'Usuário criado: ' + user.username + '. Reabra a janela para atualizar a lista.';
  }
 } catch (error) {
  usersStatus.textContent = error.message;
 } finally {
  button.disabled = false;
 }
};
const manageForm = byId('manage-form');
const manageAction = manageForm.elements.namedItem('action');
const managePassword = manageForm.elements.namedItem('password');
manageAction.onchange = () => {
 byId('manage-role').hidden = manageAction.value !== 'role';
 byId('manage-password').hidden = manageAction.value !== 'password';
 managePassword.required = manageAction.value === 'password';
 if (!managePassword.required) managePassword.value = '';
};
manageForm.onsubmit = async event => {
 event.preventDefault();
 const button = manageForm.querySelector('button');
 button.disabled = true;
 try {
  const result = await api('users/manage', Object.fromEntries(new FormData(manageForm)));
  if (result.renew) { leavePanel(); return; }
  usersStatus.textContent = 'Conta atualizada.';
  await loadUsers();
 } catch (error) { usersStatus.textContent = error.message; }
 finally { managePassword.value = ''; button.disabled = false; }
};
const fields = ['nome','matricula','vulgo','vinculo','funcao','local','repercussao','ocorrencias'];
let tableSequence = 0, lookupSequence = 0, tablePage = 1, lookupPage = 1;
const search = byId('search'), locationFilter = byId('location'), group = byId('group');
const rows = byId('rows'), editor = byId('editor'), details = byId('details'), form = byId('form');
const normalize = value => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('pt-BR').trim();
const stateFilter = byId('record-state');
const tableFilters = () => ({q:search.value,local:locationFilter.value,vinculo:group.value,situacao:stateFilter.value});
const getRecord = key => api('record?' + new URLSearchParams({key}));
async function openRecord(key, fromLookup) {
 const user = account;
 try {
  const row = await getRecord(key);
  if (account === user) openProfile(row, fromLookup);
 } catch (error) { if (account === user) displayError(error); }
}
function displayError(error) {
 if (byId('management').hidden) {
  byId('home-status').hidden = false;
  byId('home-status').textContent = error.message;
 } else showTableStatus(error.message);
}
const photoUrls = new Set();
async function loadPhoto(item, image, link = null) {
 const sequence = photoSequence;
 try {
  const response = await fetch('/api/photos/' + item.id, {headers:sessionHeaders()});
  if (sequence !== photoSequence) return false;
  if (response.status === 401) {
   leavePanel();
   loginError.textContent = 'Sessão encerrada. Entre novamente.';
   return false;
  }
  if (!response.ok) throw new Error('Não foi possível carregar a foto.');
  const blob = await response.blob();
  if (sequence !== photoSequence) return false;
  const url = URL.createObjectURL(blob);
  photoUrls.add(url);
  image.src = url;
  if (link) link.href = url;
  return true;
 } catch {
  if (sequence === photoSequence) photoStatus.textContent = 'Não foi possível carregar uma ou mais fotos.';
  return false;
 }
}
const profile = byId('profile');
const alignProfileWidth = () => {
 const width = byId('panel-main').getBoundingClientRect().width;
 if (width > 0) profile.style.setProperty('--profile-panel-width', width + 'px');
};
window.addEventListener('resize', () => { if (profile.open) alignProfileWidth(); });
const photoForm = byId('photo-form');
const photoDialog = byId('photo-dialog');
const photoCategory = byId('photo-category');
const photoFile = byId('photo-file');
const photoCamera = byId('photo-camera');
const photoHeading = byId('profile-photo');
const photoStatus = byId('photos-status');
const photoGallery = byId('photo-galleries');
const canContribute = () => ['admin', 'editor'].includes(account?.role);
const photoGroups = [
 ['trajetoria', '', 'Bilhetes'],
 ['diversas', '', 'Fotos diversas'],
 ['tatuagem', 'inclusao', 'Tatuagens'],
 ['tatuagem', '', 'Tatuagens com origem não informada'],
 ['tatuagem', 'unidade', 'Tatuagens Posteriores']
];
const localDate = () => new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Sao_Paulo'}).format(new Date());
const observedDate = value => value.split('-').reverse().join('/');
const savedDate = value => new Intl.DateTimeFormat('pt-BR',{
 dateStyle:'short', timeStyle:'short', timeZone:'America/Sao_Paulo'
}).format(new Date(value.replace(' ','T') + 'Z'));
function datedLabel(item) {
 return (item.observed_on ? 'Observado em ' + observedDate(item.observed_on) + ' · ' : '')
  + 'Registrado em ' + savedDate(item.created_at);
}
let photoRow = null;
let photoSequence = 0;

let editingPhoto = null;
let pendingPhotoDeletion = null;
const photoView = byId('photo-view-dialog');
const photoDeleteDialog = byId('photo-delete-dialog');
const canDeletePhotos = () => account?.role === 'admin';
async function openPhotoView(item, source, label) {
 if (!photoRow || photoView.open || (item.has_image && !source)) return;
 const row = photoRow;
 try {
  if (item.has_image) await api('photos/view', {key:row.key, id:item.id});
 } catch (error) {
  if (photoRow === row && profile.open) {
   const status = byId('profile-status');
   status.textContent = error.message;
   status.hidden = false;
  }
  return;
 }
 if (photoRow !== row || !profile.open || photoView.open) return;
 byId('photo-view-title').textContent = label;
 const image = byId('photo-view-image');
 image.hidden = !source;
 if (source) image.src = source;
 image.alt = source ? item.description || label : '';
 byId('photo-view-description').textContent = [item.location, item.description, datedLabel(item)].filter(Boolean).join(' · ');
 const edit = byId('photo-view-edit'), remove = byId('photo-view-delete');
 edit.hidden = !canContribute();
 remove.hidden = !canDeletePhotos();
 edit.onclick = () => { photoView.close(); openPhotoEditor(item.category, item.tattoo_phase, item); };
 remove.onclick = () => { photoView.close(); openPhotoDelete(item.id); };
 photoView.showModal();
}
photoView.addEventListener('close', () => {
 byId('photo-view-image').removeAttribute('src');
 byId('photo-view-description').textContent = '';
 byId('photo-view-edit').onclick = byId('photo-view-delete').onclick = null;
});
function openPhotoDelete(id) {
 if (!canDeletePhotos() || !photoRow) return;
 pendingPhotoDeletion = {row:photoRow, id};
 byId('photo-delete-description').textContent = 'Deseja excluir este item definitivamente?';
 byId('photo-delete-error').textContent = '';
 photoDeleteDialog.showModal();
}
photoDeleteDialog.addEventListener('close', () => { pendingPhotoDeletion = null; });
byId('photo-delete-confirm').onclick = async () => {
 const pending = pendingPhotoDeletion;
 if (!pending || !canDeletePhotos()) return;
 const button = byId('photo-delete-confirm');
 button.disabled = true;
 try {
  await api('photos/delete', {key:pending.row.key, ids:[pending.id], confirmation:'EXCLUIR'});
  if (photoDeleteDialog.open) photoDeleteDialog.close();
  if (photoRow === pending.row && profile.open) {
   showPhotos(pending.row, 'Item excluído.');
   showNotes(pending.row);
  }
 } catch (error) {
  if (photoDeleteDialog.open) byId('photo-delete-error').textContent = error.message;
 } finally { button.disabled = false; }
};

function clearPhotos() {
 photoSequence++;
 for (const url of photoUrls) URL.revokeObjectURL(url);
 photoUrls.clear();
 photoRow = null;
 byId('main-photo-view').hidden = true;
 byId('main-photo-view').onclick = null;
 photoHeading.hidden = true;
 photoHeading.removeAttribute('src');
 byId('main-photo-date').textContent = '';
 byId('notes-list').replaceChildren();
 byId('notes-status').textContent = '';
 byId('photo-placeholder').hidden = false;
 byId('main-photo-button').textContent = 'Adicionar foto';
 photoGallery.replaceChildren();
 byId('repercussion-media').replaceChildren();
 photoStatus.textContent = '';
}
profile.addEventListener('close', clearPhotos);
function renderPhotoCards(items) {
 const main = items.find(item => item.category === 'principal');
 byId('main-photo-button').hidden = Boolean(main) || !canContribute();
 if (main) {

  byId('main-photo-date').textContent = main.observed_on ? observedDate(main.observed_on) : savedDate(main.created_at);
  byId('main-photo-date').title = datedLabel(main);
  loadPhoto(main, photoHeading).then(loaded => {
   if (!loaded) return;
   photoHeading.hidden = false;
   const mainView = byId('main-photo-view');
   mainView.hidden = false;
   mainView.onclick = () => openPhotoView(main, photoHeading.src, 'Foto principal');
   byId('photo-placeholder').hidden = true;
  });
 }
 for (const [category, phase, label] of [...photoGroups, ['repercussao', '', 'Fotos de repercussão']]) {
  const matching = items.filter(item => item.category === category && (category !== 'tatuagem' || (item.tattoo_phase || '') === phase));
  if (category === 'tatuagem' && !phase && !matching.length) continue;
  const heading = document.createElement('h4');
  heading.textContent = label;
  const grid = document.createElement('div');
  grid.className = 'photo-grid';
  if (!matching.length) {
   const empty = document.createElement('span');
   empty.className = 'muted';
   empty.textContent = 'Nenhum item cadastrado.';
   grid.append(empty);
  }
  for (const item of matching) {
   const card = document.createElement('figure');
   card.className = 'photo-card';
   if (item.has_image) {
    const image = document.createElement('img');
    const link = document.createElement('a');
    loadPhoto(item, image, link);
    image.alt = item.description || label;
    image.loading = 'lazy';
    link.onclick = event => {
     if (!link.hasAttribute('href')) return;
     event.preventDefault();
     openPhotoView(item, image.src, label);
    };
    link.append(image);
    card.append(link);
   }
   const caption = document.createElement('figcaption');
   const date = document.createElement('small');
   caption.textContent = [item.location, item.description].filter(Boolean).join(' · ') || label;
   date.textContent = datedLabel(item);
   caption.append(date);
   if (category === 'tatuagem' && !phase && canContribute()) {
    const classify = document.createElement('button');
    classify.type = 'button';
    classify.textContent = 'Classificar';
    classify.onclick = () => openClassification(item);
    caption.append(classify);
   }
   card.append(caption);
   if (!item.has_image) {
    const detailsButton = document.createElement('button');
    detailsButton.type = 'button';
    detailsButton.textContent = 'Ver detalhes';
    detailsButton.onclick = () => openPhotoView(item, '', label);
    caption.append(detailsButton);
   }
   grid.append(card);
  }

  const sectionHeader = document.createElement('div');
  sectionHeader.className = 'photo-category-header';
  sectionHeader.append(heading);
  if (canContribute() && (category !== 'tatuagem' || phase)) {
   const button = document.createElement('button');
   button.type = 'button';
   button.className = 'photo-category-button';
   button.textContent = category === 'tatuagem' ? 'Adicionar tatuagem' : 'Adicionar foto';
   button.setAttribute('aria-label', button.textContent + ' · ' + label);
   button.onclick = () => openPhotoEditor(category, phase);
   sectionHeader.append(button);
  }
  const group = document.createElement('section');
  group.className = 'photo-group';
  group.append(sectionHeader, grid);
  (category === 'repercussao' ? byId('repercussion-media') : photoGallery).append(group);
 }
}
async function showPhotos(row, message) {
 clearPhotos();
 const sequence = photoSequence;
 photoRow = row;
 byId('main-photo-button').hidden = true;
 photoStatus.textContent = 'Carregando fotos…';
 try {
  const items = await api('photos?' + new URLSearchParams({matricula:row.matricula}));
  if (sequence !== photoSequence || !profile.open) return;
  renderPhotoCards(items);
  photoStatus.textContent = message || '';
  if (message) {
   const status = byId('profile-status');
   status.textContent = message;
   status.hidden = false;
  }
 } catch (error) {
  if (sequence === photoSequence && profile.open) photoStatus.textContent = error.message;
 }
}
function configurePhotoForm() {
 const tattoo = photoCategory.value === 'tatuagem';
 byId('tattoo-location').hidden = !tattoo;
 byId('tattoo-phase').hidden = !tattoo;
 photoForm.elements.namedItem('tattoo_phase').required = tattoo && !editingPhoto;
 photoForm.elements.namedItem('observed_on').required = !editingPhoto;
 photoForm.elements.namedItem('location').required = tattoo && !editingPhoto;
 photoForm.elements.namedItem('description').required = tattoo && !editingPhoto;
 byId('photo-hint').textContent = editingPhoto ? 'Para trocar a imagem, selecione outro arquivo. Sem arquivo novo, a foto atual é preservada.' : tattoo
  ? 'A foto da tatuagem é opcional. Use JPEG, PNG ou WebP, até 8 MB.'
  : 'JPEG, PNG ou WebP, até 8 MB. Uma nova foto principal substitui a anterior.';
}
photoCategory.onchange = configurePhotoForm;
photoFile.onchange = () => { if (photoFile.files.length) photoCamera.value = ''; };
photoCamera.onchange = () => { if (photoCamera.files.length) photoFile.value = ''; };

function openPhotoEditor(category, phase = '', item = null) {
 if (!photoRow || !canContribute()) return;
 editingPhoto = item;
 photoForm.reset();
 byId('photo-title').textContent = item ? 'Editar' : 'Adicionar foto ou tatuagem';
 photoCategory.disabled = Boolean(item);
 photoCategory.value = category;
 photoForm.elements.namedItem('tattoo_phase').value = phase || '';
 photoForm.elements.namedItem('observed_on').value = item ? item.observed_on || '' : localDate();
 photoForm.elements.namedItem('location').value = item?.location || '';
 photoForm.elements.namedItem('description').value = item?.description || '';
 byId('photo-error').textContent = '';
 configurePhotoForm();
 photoDialog.showModal();
}
byId('main-photo-button').onclick = () => openPhotoEditor('principal');
byId('photo-cancel').onclick = () => photoDialog.close();
photoForm.onsubmit = async event => {
 event.preventDefault();
 const row = photoRow;
 if (!row) return;
 const data = new FormData(photoForm);
 data.set('matricula', row.matricula);
 if (photoCategory.value !== 'tatuagem') data.delete('location');
 const file = photoCamera.files[0] || photoFile.files[0];
 const error = byId('photo-error');
 error.textContent = '';
 if (!file && !editingPhoto && photoCategory.value !== 'tatuagem') {
  error.textContent = 'Selecione ou tire uma foto.';
  return;
 }
 if (file && file.size > 8 * 1024 * 1024) {
  error.textContent = 'A foto deve ter até 8 MB.';
  return;
 }
 if (file) data.set('photo', file);
 if (editingPhoto) data.set('id', editingPhoto.id);
 const submit = photoForm.querySelector('button.primary');
 submit.disabled = true;
 try {
  await api(editingPhoto ? 'photos/edit' : 'photos', data);
  photoDialog.close();
  if (photoRow === row && profile.open) { showPhotos(row, 'Item salvo na ficha.'); showNotes(row); }
 } catch (failure) {
  error.textContent = failure.message;
 } finally {
  submit.disabled = false;
 }
};
const initials = name => name.split(/\s+/).slice(0,2).map(part => part[0]).join('').toUpperCase();
const incidentLabels = {
 data:'Data da falta', comunicado:'Comunicado de evento', descricao:'Descrição da falta',
 tipo:'Tipo de falta', situacao:'Situação', procedencia:'Procedência da falta'
};
function readIncidents(value) {
 if (!value) return [];
 try {
  const rows = JSON.parse(value);
  return Array.isArray(rows) ? rows.filter(row => row && typeof row === 'object' && !Array.isArray(row)) : [];
 } catch { return []; }
}
function incidentTexts(row) {
 const detailed = readIncidents(row.faltas_detalhadas).map(entry => Object.entries(incidentLabels)
  .filter(([field]) => entry[field])
  .map(([field, label]) => label + ': ' + (field === 'data' ? observedDate(entry[field]) : entry[field]))
  .join('\n')).filter(Boolean);
 const previous = (row.ocorrencias || '').split(/\r?\n/).map(value => value.trim()).filter(Boolean);
 return [...detailed, ...previous];
}
function openIncidents(row, fromProfile = false) {
 byId('detail-name').textContent = row.nome + ' · ' + row.matricula;
 const content = byId('detail-text');
 const entries = incidentTexts(row);
 const list = document.createElement('ul');
 list.className = 'incident-list';
 for (const entry of entries) {
  const item = document.createElement('li');
  item.className = 'incident';
  item.textContent = entry;
  list.append(item);
 }
 content.replaceChildren(entries.length ? list : 'Nenhuma falta disciplinar registrada.');
 byId('detail-back').textContent = fromProfile ? 'Voltar à ficha' : 'Voltar à tabela';
 details.showModal();
}
function createWebLink(value, label) {
 if (!/^https?:\/\/\S+$/i.test(value)) return null;
 try {
  const url = new URL(value);
  const link = document.createElement('a');
  link.className = 'row-link';
  link.href = url.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = label;
  link.title = value;
  return link;
 } catch {
  return null;
 }
}
function appendRepercussion(element, text) {
 for (const part of text.split(/(https?:\/\/[^\s<>"']+)/gi)) {
  const url = part.replace(/[.,;!?]+$/, '');
  const link = createWebLink(url, url);
  if (link) element.append(link, part.slice(url.length));
  else element.append(part);
 }
}
function openProfile(row, fromLookup = false) {
 const profileStatus = byId('profile-status');
 profileStatus.hidden = true;
 byId('profile-name').textContent = row.nome;
 const inactive = row.situacao === 'inativo';
 byId('profile-inactive').hidden = !inactive;
 const stateButton = byId('profile-state'), deleteButton = byId('profile-delete');
 stateButton.hidden = deleteButton.hidden = account?.role !== 'admin';
 stateButton.textContent = inactive ? 'Reativar' : 'Inativar';
 stateButton.onclick = () => openRecordManagement(inactive ? 'reativar' : 'inativar', row.key);
 deleteButton.onclick = () => openRecordManagement('excluir', row.key);
 byId('profile-registration').textContent = row.matricula || '—';

 const facts = byId('profile-fields');
 const summary = byId('profile-summary-fields');
 facts.replaceChildren();
 summary.replaceChildren();
 const labels = {vulgo:'Vulgo', funcao:'Função', vinculo:'Facção', local:'Localização', informacoes:'Informações adicionais', repercussao:'Repercussão'};
 for (const [field, label] of Object.entries(labels)) {
  const fact = document.createElement('div');
  fact.className = 'fact fact-' + field;
  const term = document.createElement('dt');
  const value = document.createElement('dd');
  term.textContent = label;
  const text = field === 'informacoes' ? (row[field] || '').replace(/(?:\r?\n[ \t]*){3,}/g, '\n\n') : row[field];
  if (field === 'repercussao') appendRepercussion(value, text || '—');
  else value.append(text || '—');
  fact.append(term, value);
  if (field === 'informacoes' || field === 'repercussao') facts.append(fact);
  else {
   value.tabIndex = 0;
   value.title = text || '—';
   summary.append(fact);
  }
 }
 byId('profile-incidents').onclick = () => openIncidents(row, true);
 byId('profile-edit').onclick = () => openEditor(row, fromLookup);
 const exportDialog = byId('profile-export-dialog');
 const exportProfile = format => exportRecords(format, {key:row.key}, 'Ficha individual', profileStatus);
 byId('profile-export').onclick = () => exportDialog.showModal();
 byId('profile-export-xlsx').onclick = () => { exportDialog.close(); exportProfile('xlsx'); };
 byId('profile-export-pdf').onclick = () => { exportDialog.close(); exportProfile('pdf'); };
 byId('profile-print').onclick = () => exportProfile('pdf');
 if (!profile.open) {
  alignProfileWidth();
  profile.showModal();
  byId('profile-content').scrollTop = 0;
 }
 showPhotos(row);
 byId('record-dates').textContent = [
  row.created_at && 'Ficha cadastrada em ' + savedDate(row.created_at),
  row.updated_at && row.updated_at !== row.created_at && 'Atualizada em ' + savedDate(row.updated_at)
 ].filter(Boolean).join(' · ');
 showNotes(row);
}
const lookup = byId('lookup');
const feedback = byId('lookup-feedback');
const results = byId('lookup-results');
function clearLookupResults() {
 lookupSequence++;
 results.replaceChildren();
 results.hidden = feedback.hidden = byId('lookup-pages').hidden = true;
}
async function runLookup(page = 1) {
 clearLookupResults();
 if (!lookup.value.trim()) { lookup.reportValidity(); return; }
 const sequence = lookupSequence;
 try {
  const result = await api('records?' + new URLSearchParams({q:lookup.value, page, mode:'lookup'}));
  if (sequence !== lookupSequence) return;
  lookupPage = result.page;
  if (result.total === 1 && result.items.length) {
   await openRecord(result.items[0].key, true);
   return;
  }
  feedback.hidden = false;
  feedback.textContent = result.total ? result.total + ' registros · Página ' + page : 'Nenhum registro encontrado.';
  results.hidden = !result.items.length;
  byId('lookup-pages').hidden = result.total <= result.size;
  byId('lookup-prev').disabled = page <= 1;
  byId('lookup-next').disabled = page * result.size >= result.total;
  for (const row of result.items) {
   const item = document.createElement('li');
   const button = document.createElement('button');
   button.textContent = row.nome + ' · ' + row.matricula + (row.vulgo ? ' · ' + row.vulgo : '') + (row.situacao === 'inativo' ? ' · Inativo' : '');
   button.onclick = () => openRecord(row.key, true);
   item.append(button);
   results.append(item);
  }
 } catch (error) {
  if (sequence === lookupSequence) { feedback.hidden = false; feedback.textContent = error.message; }
 }
}
byId('lookup-prev').onclick = () => runLookup(lookupPage - 1);
byId('lookup-next').onclick = () => runLookup(lookupPage + 1);
byId('lookup-form').onsubmit = event => { event.preventDefault(); runLookup(); };
lookup.oninput = clearLookupResults;
for (const example of document.querySelectorAll('[data-query]')) {
 example.onclick = () => { lookup.value = example.dataset.query; runLookup(); };
}
function showHome() {
 byId('management').hidden = true;
 byId('home').hidden = false;
 clearLookupResults();
 lookup.focus();
}
byId('go-home').onclick = byId('back-home').onclick = showHome;
function showTable() {
 byId('home').hidden = true;
 byId('management').hidden = false;
 search.focus();
 refresh();
}
byId('go-table').onclick = showTable;
const columnLabels = {
 nome:'Nome', matricula:'Matrícula', vulgo:'Vulgo / Apelido',
 vinculo:'Facção', funcao:'Função', local:'Localização',
 repercussao:'Repercussão', ocorrencias:'Faltas disciplinares', informacoes:'Informações adicionais',
 faltas_detalhadas:'Faltas disciplinares estruturadas'
};
const aliases = {
 nome:['nome','nome completo'], matricula:['matricula'], vulgo:['vulgo apelido','vulgo','apelido'],
 vinculo:['vinculo informado','vinculo','faccao'], funcao:['funcao observacao','funcao','observacao','observacoes'],
 local:['localizacao','local','pavilhao'], repercussao:['repercussao'],
 ocorrencias:['faltas disciplinares','ocorrencias disciplinares','ocorrencias'], informacoes:['informacoes adicionais','informacoes'], faltas_detalhadas:['faltas disciplinares estruturadas']
};
const requiredColumns = ['nome','matricula','local'];
const normalizeHeader = value => normalize(String(value ?? '')).replace(/[^a-z0-9]+/g,' ').trim();
function readImport(data) {
 const headers = (data[0] || []).map(normalizeHeader);
 const columns = Object.entries(aliases).map(([field,names]) => [field,headers.findIndex(header => names.includes(header))]);
 const missing = columns.filter(([field,index]) => index < 0 && requiredColumns.includes(field));
 if (missing.length) throw new Error('Cabeçalhos obrigatórios ausentes: ' + missing.map(([field]) => columnLabels[field]).join(', '));
 return data.slice(1).flatMap((cells,index) => cells.some(cell => String(cell ?? '').trim())
  ? [{line:index + 2, record:Object.fromEntries(columns.map(([field,col]) => [field,String(cells[col] ?? '').trim()]))}] : []);
}
const importDialog = byId('import-dialog');
const importFile = byId('import-file');
const importMessage = byId('import-message');
const importReview = byId('import-review');
const importConfirm = byId('import-confirm');
let importVersion = 0;
let importData = [];
function resetImport() {
 importData = [];
 importReview.hidden = true;
 importConfirm.disabled = true;
 importMessage.textContent = '';
}
function openImport() {
 importVersion++;
 resetImport();
 importFile.value = '';
 importDialog.showModal();
}
byId('home-import').onclick = byId('table-import').onclick = openImport;

const photoImportDialog = byId('photo-import-dialog');
const photoImportForm = byId('photo-import-form');
const photoImportFile = byId('photo-import-file');
const photoImportStatus = byId('photo-import-status');
const photoImportReview = byId('photo-import-review');
const photoImportPreview = byId('photo-import-preview');
const photoImportCommit = byId('photo-import-commit');
const photoImportReplace = byId('photo-import-replace');
const photoImportClose = byId('photo-import-close');
let photoImportPlan = null;
let photoImportBusy = false;
function resetPhotoImport() {
 photoImportPlan = null;
 photoImportReview.hidden = true;
 photoImportReview.replaceChildren();
 photoImportStatus.textContent = '';
 byId('photo-import-replace-label').hidden = true;
 photoImportReplace.checked = false;
 photoImportCommit.disabled = true;
}
function setPhotoImportBusy(busy) {
 photoImportBusy = busy;
 for (const element of [photoImportFile, photoImportPreview, photoImportReplace, photoImportClose]) element.disabled = busy;
 const hasNew = photoImportPlan?.items.some(item => item.status === 'novo');
 const hasReplacement = photoImportPlan?.items.some(item => item.status === 'substituir');
 photoImportCommit.disabled = busy || !(hasNew || (photoImportReplace.checked && hasReplacement));
}
function openPhotoImport() {
 photoImportForm.reset();
 resetPhotoImport();
 photoImportDialog.showModal();
}
byId('home-import-photos').onclick = byId('table-import-photos').onclick = openPhotoImport;
photoImportClose.onclick = () => photoImportDialog.close();
photoImportDialog.addEventListener('cancel', event => { if (photoImportBusy) event.preventDefault(); });
photoImportDialog.addEventListener('close', () => { photoImportForm.reset(); resetPhotoImport(); });
photoImportFile.onchange = resetPhotoImport;
photoImportReplace.onchange = () => setPhotoImportBusy(false);
function photoArchivePayload(mode) {
 const data = new FormData();
 data.set('archive', photoImportFile.files[0]);
 data.set('mode', mode);
 return data;
}
photoImportForm.onsubmit = async event => {
 event.preventDefault();
 if (photoImportBusy || !photoImportFile.files[0]) return;
 resetPhotoImport();
 if (photoImportFile.files[0].size > 23 * 1024 * 1024) {
  photoImportStatus.textContent = 'Divida o lote em arquivos de até 23 MB.';
  return;
 }
 const data = photoArchivePayload('preview');
 setPhotoImportBusy(true);
 photoImportStatus.textContent = 'Conferindo arquivos e matrículas…';
 try {
  photoImportPlan = await api('photos/import-zip', data);
  const rows = photoImportPlan.items;
  fillList('photo-import-review', rows.map(item => {
   const category = item.categoria === 'principal' ? 'foto principal' : 'tatuagem pendente';
   const target = item.nome ? ' · ' + item.nome + ' · ' + category : '';
   const status = item.motivo || (item.status === 'substituir' ? 'Foto principal já cadastrada.' : 'Pronta para importar.');
   return item.arquivo + target + ' · ' + status;
  }));
  photoImportReview.hidden = false;
  byId('photo-import-replace-label').hidden = !rows.some(item => item.status === 'substituir');
  const ready = rows.filter(item => item.status === 'novo').length;
  photoImportStatus.textContent = rows.length + ' arquivo(s) conferido(s) · ' + ready + ' novo(s).';
 } catch (error) {
  if (photoImportDialog.open) photoImportStatus.textContent = error.message;
 } finally { setPhotoImportBusy(false); }
};
photoImportCommit.onclick = async () => {
 if (photoImportBusy || !photoImportPlan) return;
 const data = photoArchivePayload('commit');
 data.set('plan', photoImportPlan.plan);
 if (photoImportReplace.checked) data.set('replace', '1');
 setPhotoImportBusy(true);
 photoImportStatus.textContent = 'Importando fotos…';
 try {
  const result = await api('photos/import-zip', data);
  resetPhotoImport();
  photoImportStatus.textContent = result.imported + ' foto(s) importada(s) · ' + result.ignored + ' arquivo(s) ignorado(s).';
 } catch (error) {
  if (photoImportDialog.open) {
   if (error.status === 409) resetPhotoImport();
   photoImportStatus.textContent = error.message;
  }
 } finally { setPhotoImportBusy(false); }
};

function downloadWorkbook(rows, filename) {
 const workbook = XLSX.utils.book_new();
 const sheet = XLSX.utils.aoa_to_sheet([Object.values(columnLabels), ...rows.map(row => Object.keys(columnLabels).map(field => String(row[field] ?? '')))]);
 sheet['!cols'] = Object.values(columnLabels).map(label => ({wch:Math.max(16,label.length + 4)}));
 XLSX.utils.book_append_sheet(workbook,sheet,'Registros');
 XLSX.writeFile(workbook, filename);
}
byId('import-template').onclick = () => downloadWorkbook([], 'modelo-de-registros.xlsx');
function printReport(entries, scope) {
 const date = new Intl.DateTimeFormat('pt-BR',{dateStyle:'short',timeStyle:'short'}).format(new Date());
 byId('report-summary').textContent = scope + ' · ' + entries.length + ' registro(s) · Emitido em ' + date;
 const report = byId('report-records');
 report.replaceChildren();
 if (!entries.length) report.textContent = 'Nenhum registro para o relatório.';
 for (const row of entries) {
  const article = document.createElement('article');
  const title = document.createElement('h2');
  title.textContent = row.nome;
  const identity = document.createElement('p');
  identity.textContent = 'Matrícula ' + row.matricula + (row.vulgo ? ' · Vulgo / Apelido ' + row.vulgo : '');
  article.append(title, identity);
  for (const field of ['local','vinculo','funcao','repercussao','informacoes','ocorrencias']) {
   const text = field === 'ocorrencias' ? incidentTexts(row).join('\n\n') : row[field];
   if (!text) continue;
   const label = document.createElement('h3');
   const value = document.createElement('p');
   label.textContent = columnLabels[field];
   value.textContent = text;
   article.append(label, value);
  }
  report.append(article);
 }
 document.body.classList.add('printing-report');
 window.print();
};
function fillList(id, values) {
 const fragment = document.createDocumentFragment();
 for (const value of values) {
  const li = document.createElement('li');
  li.textContent = value;
  fragment.append(li);
 }
 byId(id).replaceChildren(fragment);
}
importFile.onchange = async () => {
 const version = ++importVersion;
 resetImport();
 const file = importFile.files[0];
 if (!file) return;
 importMessage.textContent = 'Lendo a planilha…';
 try {
  if (file.size > 12 * 1024 * 1024) throw new Error('Selecione uma planilha de até 12 MB.');
  const bytes = await file.arrayBuffer();
  if (version !== importVersion || !importDialog.open) return;
  let codepage;
  if (/\.csv$/i.test(file.name)) {
   try {
    new TextDecoder('utf-8', {fatal:true}).decode(bytes);
    codepage = 65001;
   } catch {
    codepage = 1252;
   }
  }
  const workbook = XLSX.read(bytes, {raw:true, sheetRows:20002, sheets:0, codepage});
  const firstSheet = workbook.Sheets[workbook.SheetNames[0]];
  if (!firstSheet?.['!ref']) throw new Error('A primeira aba está vazia.');
  const usedRange = XLSX.utils.decode_range(firstSheet['!ref']);
  if (usedRange.e.c > 127) throw new Error('Use a planilha modelo com as colunas do painel.');
  const data = XLSX.utils.sheet_to_json(firstSheet,{header:1,raw:false,defval:'',blankrows:true,range:0});
  if (data.length > 20001) throw new Error('Use até 20.000 linhas de dados.');
  const candidates = readImport(data);
  if (!candidates.length) throw new Error('A planilha não contém registros.');
  const preview = await api('records/import-preview', {records:candidates});
  if (version !== importVersion || !importDialog.open) return;
  const accepted = new Set(preview.valid);
  importData = candidates.filter(item => accepted.has(item.line));
  const valid = importData.map(item => item.record);
  const errors = preview.problems.map(problem => 'Linha ' + problem.line + ': ' + problem.message);
  importMessage.textContent = valid.length + ' linha(s) pronta(s) para importar e ' + errors.length + ' ignorada(s).';
  fillList('import-preview', valid.slice(0,10).map(row => row.nome + ' · ' + row.matricula + ' · ' + row.local));
  if (valid.length > 10) byId('import-preview').lastElementChild.insertAdjacentText('beforeend',' (mostrando os primeiros 10)');
  fillList('import-errors', errors);
  byId('import-problems').hidden = !errors.length;
  byId('import-problems').open = false;
  importReview.hidden = !valid.length && !errors.length;
  importConfirm.disabled = !valid.length;
 } catch (error) {
  importMessage.textContent = 'Não foi possível importar. ' + error.message;
 }
};
function showTableStatus(message) {
 const status = byId('status');
 status.hidden = false;
 status.textContent = message;
}

importConfirm.onclick = async () => {
 importConfirm.disabled = true;
 let summary;
 try {
  summary = await api('records/import', {records:importData});
 } catch (error) {
  importMessage.textContent = error.message;
  if (error.status !== 409) importConfirm.disabled = false;
  return;
 }
 resetImport();
 importDialog.close();
 search.value = locationFilter.value = group.value = '';
 clearLookupResults();
 byId('home').hidden = true;
 byId('management').hidden = false;
 await refresh();
 showTableStatus(summary.imported + ' registro(s) importado(s).');
};
function populate(select, values) {
 const selected = select.value;
 const fragment = document.createDocumentFragment();
 fragment.append(new Option('Todos',''));
 for (const value of values) fragment.append(new Option(value,value));
 select.replaceChildren(fragment);
 select.value = values.includes(selected) ? selected : '';
}
async function refresh() {
 if (!account) return;
 const user = account;
 try {
  const filters = await api('record-filters');
  if (account !== user) return;
  populate(locationFilter, filters.local);
  populate(group, filters.vinculo);
  await render();
 } catch (error) { if (account === user) displayError(error); }
}
let tableOrder = 'nome';
function sortTable(field) {
 if (tableOrder === field) return;
 tableOrder = field;
 byId('name-sort-header').setAttribute('aria-sort', field === 'nome' ? 'ascending' : 'none');
 byId('registration-sort-header').setAttribute('aria-sort', field === 'matricula' ? 'ascending' : 'none');
 render();
}
byId('sort-by-name').onclick = () => sortTable('nome');
byId('sort-by-registration').onclick = () => sortTable('matricula');
async function render(page = 1) {
 if (!account) return;
 const sequence = ++tableSequence;
 try {
  const result = await api('records?' + new URLSearchParams({...tableFilters(),page,ordem:tableOrder}));
  if (sequence !== tableSequence) return;
  tablePage = result.page;
  excelTotal = result.total;
  updateExcelSelection();
  byId('count').textContent = result.total + ' registro(s) · Página ' + page;
  byId('table-prev').disabled = page <= 1;
  byId('table-next').disabled = page * result.size >= result.total;
  rows.replaceChildren();
  for (const row of result.items) {
   const tr = rows.insertRow();
   if (canContribute()) {
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.className = 'excel-row-choice';
    box.setAttribute('aria-label', 'Selecionar ' + row.nome);
    box.dataset.key = row.key;
    box.checked = excelAll ? !excelKeys.has(row.key) : excelKeys.has(row.key);
    box.onchange = () => {
     if (box.checked !== excelAll) excelKeys.add(row.key);
     else excelKeys.delete(row.key);
     updateExcelSelection();
    };
    const choice = tr.insertCell();
    choice.className = 'record-choice-cell';
    choice.append(box);
   }
   const button = document.createElement('button');
   button.type = 'button';
   button.className = 'record-name-button';
   button.textContent = row.nome;
   button.onclick = () => openRecord(row.key, false);
   const nameCell = tr.insertCell();
   nameCell.append(button);
   if (row.situacao === 'inativo') {
    const badge = document.createElement('span');
    badge.className = 'inactive-label';
    badge.textContent = 'Inativo';
    nameCell.append(badge);
   }
   const registration = tr.insertCell();
   registration.className = 'record-id-cell';
   registration.textContent = row.matricula || '—';
   for (const field of ['vulgo','vinculo','local']) tr.insertCell().textContent = row[field] || '—';
  }
  if (!result.items.length) {
   const cell = rows.insertRow().insertCell();
   cell.colSpan = canContribute() ? 6 : 5;
   cell.textContent = 'Nenhum registro corresponde aos filtros.';
  }
 } catch (error) { if (sequence === tableSequence) displayError(error); }
}
let excelAll = false, excelTotal = 0;
const excelKeys = new Set();
const excelCheck = byId('excel-all');
function updateExcelSelection() {
 const count = excelAll ? Math.max(0, excelTotal - excelKeys.size) : excelKeys.size;
 excelCheck.checked = excelTotal > 0 && count === excelTotal;
 excelCheck.indeterminate = count > 0 && count < excelTotal;
 excelCheck.disabled = excelTotal === 0;
 for (const id of ['table-excel','table-export-pdf','table-export-csv']) {
  byId(id).disabled = count === 0;
 }
 byId('excel-count').textContent = count + ' registro(s) selecionado(s)';
 byId('selection-inactivate').disabled = count === 0 || stateFilter.value === 'inativo';
 byId('selection-reactivate').disabled = count === 0 || stateFilter.value === 'ativo';
 byId('selection-delete').disabled = count === 0;
}
function resetExcelSelection() {
 excelAll = false; excelTotal = 0; excelKeys.clear(); updateExcelSelection();
 for (const box of rows.querySelectorAll('.excel-row-choice')) { box.checked = false; box.disabled = true; }
}
excelCheck.onchange = () => {
 excelAll = excelCheck.checked; excelKeys.clear();
 for (const box of rows.querySelectorAll('.excel-row-choice')) box.checked = excelAll;
 updateExcelSelection();
};
let searchTimer;
search.oninput = () => {
 clearTimeout(searchTimer);
 resetExcelSelection();
 tableSequence++;
 searchTimer = setTimeout(render,250);
};
locationFilter.onchange = group.onchange = stateFilter.onchange = () => { resetExcelSelection(); render(); };
byId('table-prev').onclick = () => render(tablePage - 1);
byId('table-next').onclick = () => render(tablePage + 1);
byId('clear').onclick = () => { search.value = locationFilter.value = group.value = ''; stateFilter.value = 'todos'; resetExcelSelection(); render(); search.focus(); };
const managementDialog = byId('record-management-dialog');
const managementForm = byId('record-management-form');
const managementTitle = byId('record-management-title');
const managementDescription = byId('record-management-description');
const managementError = byId('record-management-error');
const managementSubmit = byId('record-management-submit');
const managementCancel = byId('record-management-cancel');
const managementActions = {inativar:'Inativar', reativar:'Reativar', excluir:'Excluir'};
let pendingManagement = null;
let managementSequence = 0;
managementDialog.addEventListener('close', () => { managementSequence++; pendingManagement = null; });
async function openRecordManagement(action, key = null) {
 if (account?.role !== 'admin' || managementDialog.open) return;
 const sequence = ++managementSequence;
 const label = managementActions[action];
 const permanent = action === 'excluir';
 managementTitle.textContent = permanent ? 'Excluir definitivamente?' : label + ' registros';
 managementDescription.textContent = 'Conferindo registros selecionados…';
 managementError.textContent = '';
 managementSubmit.textContent = permanent ? 'Sim' : label;
 managementCancel.textContent = permanent ? 'Não' : 'Cancelar';
 managementSubmit.className = permanent ? 'danger-action' : 'primary';
 managementSubmit.disabled = true;
 managementDialog.showModal();
 if (permanent) managementCancel.focus();
 const selection = key !== null ? {keys:[key]} : {
  filters:tableFilters(), [excelAll ? 'excluded' : 'keys']:[...excelKeys]
 };
 try {
  const {targets} = await api('record-management/preview', {action, ...selection});
  if (sequence !== managementSequence || !managementDialog.open) return;
  if (!targets.length) {
   managementDescription.textContent = 'Nenhum registro selecionado pode receber essa ação.';
   return;
  }
  pendingManagement = {action, targets};
  managementDescription.textContent = targets.length + ' registro(s). ' + (
   permanent ? 'As fichas, imagens e anotações vinculadas serão apagadas definitivamente.'
    : action === 'inativar' ? 'As fichas continuarão disponíveis na busca, marcadas como inativas.'
     : 'As fichas voltarão à situação ativa.');
  managementSubmit.disabled = false;
 } catch (error) {
  if (sequence === managementSequence && managementDialog.open) managementError.textContent = error.message;
 }
}
byId('selection-inactivate').onclick = () => openRecordManagement('inativar');
byId('selection-reactivate').onclick = () => openRecordManagement('reativar');
byId('selection-delete').onclick = () => openRecordManagement('excluir');
managementCancel.onclick = () => managementDialog.close();
managementForm.onsubmit = async event => {
 event.preventDefault();
 if (!pendingManagement) return;
 const operation = pendingManagement;
 managementSubmit.disabled = true;
 managementError.textContent = '';
 try {
  const {count} = await api('record-management', {...operation, confirmation:operation.action === 'excluir'});
  managementDialog.close();
  if (profile.open) profile.close();
  resetExcelSelection();
  clearLookupResults();
  showTable();
  const outcome = {inativar:'inativado(s)', reativar:'reativado(s)', excluir:'excluído(s)'}[operation.action];
  showTableStatus(count + ' registro(s) ' + outcome + '.');
 } catch (error) {
  if (managementDialog.open) {
   managementError.textContent = error.message;
   managementSubmit.disabled = error.status === 409;
  }
 }
};
const incidentEditor = byId('editor-incidents-list');
const incidentTemplate = byId('editor-incident-template');
const addIncidentButton = byId('editor-add-incident');
const removeIncidentButton = byId('editor-remove-incidents');
const incidentSelectionStatus = byId('editor-incident-selection');
const selectedIncidents = () => [...incidentEditor.querySelectorAll('.editor-incident-check:checked')];
function updateIncidentSelection() {
 const count = selectedIncidents().length;
 removeIncidentButton.disabled = count === 0;
 incidentSelectionStatus.hidden = count === 0;
 incidentSelectionStatus.textContent = count + (count === 1 ? ' falta selecionada.' : ' faltas selecionadas.');
}
function updateIncidentLabels() {
 [...incidentEditor.children].forEach((entry,index) => {
  const number = index + 1;
  entry.querySelector('legend span').textContent = 'Falta ' + number;
  entry.querySelector('.editor-incident-check').setAttribute('aria-label', 'Selecionar falta ' + number);
 });
 addIncidentButton.disabled = incidentEditor.children.length >= 100;
 updateIncidentSelection();
}
function appendIncident(values = {}, focus = false) {
 const fieldset = incidentTemplate.content.firstElementChild.cloneNode(true);
 for (const input of fieldset.querySelectorAll('[data-incident]')) input.value = values[input.dataset.incident] || '';
 incidentEditor.append(fieldset);
 updateIncidentLabels();
 if (focus) fieldset.querySelector('[data-incident="data"]').focus();
}
incidentEditor.addEventListener('change', event => {
 if (event.target.matches('.editor-incident-check')) updateIncidentSelection();
});
removeIncidentButton.onclick = () => {
 for (const checkbox of selectedIncidents()) checkbox.closest('fieldset').remove();
 updateIncidentLabels();
 addIncidentButton.focus();
};
function loadIncidentEditor(value) {
 incidentEditor.replaceChildren();
 for (const row of readIncidents(value)) appendIncident(row);
 if (!incidentEditor.children.length) appendIncident();
}
function collectIncidents() {
 return [...incidentEditor.children].map(group => Object.fromEntries(
  [...group.querySelectorAll('[data-incident]')].map(field => [field.dataset.incident, field.value.trim()])
 )).filter(row => Object.values(row).some(Boolean));
}
addIncidentButton.onclick = () => appendIncident({}, true);
const registrationInput = form.elements.namedItem('matricula');
function formatRegistration(value, keepDash = false) {
 const trimmed = value.trim();
 const match = /^([0-9][0-9. ]*)(?:-([0-9]*))?$/.exec(trimmed);
 if (!match) return trimmed;
 const base = match[1].replace(/[. ]/g, '').replace(/\B(?=([0-9]{3})+(?![0-9]))/g, '.');
 return base + (match[2] || (keepDash && trimmed.endsWith('-')) ? '-' + (match[2] || '') : '');
}
registrationInput.addEventListener('input', () => {
 if (registrationInput.readOnly) return;
 const value = registrationInput.value;
 const formatted = formatRegistration(value, true);
 if (formatted === value) return;
 const typed = value.slice(0, registrationInput.selectionStart).replace(/[^0-9-]/g, '').length;
 let cursor = 0, seen = 0;
 while (cursor < formatted.length && seen < typed) {
  if (/[0-9-]/.test(formatted[cursor])) seen++;
  cursor++;
 }
 registrationInput.value = formatted;
 registrationInput.setSelectionRange(cursor, cursor);
});
registrationInput.addEventListener('blur', () => {
 if (!registrationInput.readOnly) registrationInput.value = formatRegistration(registrationInput.value);
});
let editing = null;
let editFromLookup = false;
function openEditor(row = null, fromLookup = false) {
 editing = row;
 editFromLookup = fromLookup;
 form.reset();
 byId('error').textContent = '';
 byId('edit-review').hidden = true;
 byId('editor-repercussion-photo').hidden = !row;
 byId('editor-title').textContent = row ? 'Editar ficha' : 'Novo registro';
 byId('editor').querySelector('button.primary').textContent = row ? 'Salvar alterações' : 'Salvar registro';
 for (const field of [...fields,'informacoes']) {
  form.elements.namedItem(field).value = row?.[field] ?? '';
 }
 const legacy = byId('editor-legacy-incidents');
 legacy.hidden = !row?.ocorrencias;
 legacy.open = false;
 loadIncidentEditor(row?.faltas_detalhadas);
 form.elements.namedItem('matricula').readOnly = Boolean(row);
 editor.showModal();
}
byId('home-new').onclick = byId('new').onclick = () => openEditor();
byId('cancel').onclick = () => editor.close();
byId('editor-repercussion-photo').onclick = () => openPhotoEditor('repercussao');
byId('edit-review').onclick = async () => {
 const previous = editing;
 try {
  const current = await getRecord(previous.key);
  if (!editor.open || editing !== previous) return;
  const changed = Object.keys(columnLabels).filter(field => previous[field] !== current[field]);
  const details = changed.map(field => columnLabels[field] + ': ' + (current[field] || '—')).join('\n\n');
  if (!window.confirm('Alterações no servidor:\n' + details + '\n\nManter suas edições para revisão?')) return;
  for (const field of changed) {
   if (field === 'faltas_detalhadas') {
    const before = JSON.stringify(readIncidents(previous[field]));
    if (JSON.stringify(collectIncidents()) === before) loadIncidentEditor(current[field]);
    continue;
   }
   const input = form.elements.namedItem(field);
   if (input.value.trim() === (previous[field] || '')) input.value = current[field] || '';
  }
  byId('editor-legacy-incidents').hidden = !form.elements.namedItem('ocorrencias').value;
  editing = current;
  byId('edit-review').hidden = true;
  byId('error').textContent = 'Revise os campos antes de salvar novamente.';
 } catch (error) { byId('error').textContent = error.message; }
};
form.onsubmit = async event => {
 event.preventDefault();
 const data = new FormData(form);
 const row = Object.fromEntries(fields.map(field => [field, String(data.get(field)).trim()]));
 row.informacoes = String(data.get('informacoes')).trim();
 const incidents = collectIncidents();
 row.faltas_detalhadas = incidents.length ? JSON.stringify(incidents) : '';
 if (!row.nome || !row.matricula || !row.local) { byId('error').textContent = 'Preencha nome, matrícula e localização.'; return; }

 const button = editor.querySelector('button.primary');
 button.disabled = true;
 let updated;
 try {
  updated = await api('records', {record:row, version:editing?.version ?? null});

 } catch (error) {
  byId('error').textContent = error.message;
  byId('edit-review').hidden = !(editing && error.status === 409);
  return;
 } finally {
  button.disabled = false;
 }
 search.value = locationFilter.value = group.value = '';
 refresh();
 editor.close();
 clearLookupResults();
 if (editing) {
  openProfile(updated, editFromLookup);
  const status = byId('profile-status');
  status.textContent = 'Alterações salvas.';
  status.hidden = false;
 }
 const message = 'Registro salvo: ' + row.nome;
 showTableStatus(message);
 byId('home-status').hidden = false;
 byId('home-status').textContent = message;
};
window.addEventListener('afterprint', () => document.body.classList.remove('printing-report'));
async function exportRecords(format, filters, scope, status) {
 try {
  const {rows:entries} = await api('exports', {...filters,format});
  if (format === 'xlsx') downloadWorkbook(entries,'registros.xlsx');
  else if (format === 'pdf') printReport(entries,scope);
  else {
   const quote = value => {
    const safe = /^[\s\uFEFF]*[=+\-@]|^[\t\r\n]/.test(value) ? "'" + value : value;
    return '"' + safe.replaceAll('"','""') + '"';
   };
   const data = [Object.values(columnLabels), ...entries.map(row => Object.keys(columnLabels).map(field => row[field] || ''))];
   const url = URL.createObjectURL(new Blob(['\uFEFF',data.map(line => line.map(quote).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
   const link = document.createElement('a');
   link.href = url;
   link.download = 'registros.csv';
   link.click();
   setTimeout(() => URL.revokeObjectURL(url),1000);
  }
 } catch (error) {
  if (status) { status.hidden = false; status.textContent = error.message; }
  else displayError(error);
 }
}
byId('home-excel').onclick = showTable;
byId('home-pdf').onclick = () => exportRecords('pdf',{},'Todos os registros');
const tableExportDialog = byId('table-export-dialog');
byId('table-export').onclick = () => tableExportDialog.showModal();
function exportTable(format) {
 const count = excelAll ? excelTotal - excelKeys.size : excelKeys.size;
 if (count <= 0) return;
 const filters = {...tableFilters(), [excelAll ? 'excluded' : 'keys']:[...excelKeys]};
 tableExportDialog.close();
 exportRecords(format, filters, 'Registros selecionados');
}
byId('table-excel').onclick = () => exportTable('xlsx');
byId('table-export-pdf').onclick = () => exportTable('pdf');
byId('table-export-csv').onclick = () => exportTable('csv');
setLoginView(false);
if (tabToken) api('me').then(enterPanel).catch(error => {
 if (error.status === 401) setTabToken('');
 else loginError.textContent = 'Não foi possível conectar ao servidor. Atualize a página.';
});

const noteForm = byId('note-form');
const noteDialog = byId('note-dialog');
const classifyForm = byId('classify-form');
const classifyDialog = byId('classify-dialog');
let classification = null;
let notesSequence = 0;
async function showNotes(row) {
 const sequence = ++notesSequence;
 const list = byId('notes-list');
 const status = byId('notes-status');
 list.replaceChildren();
 status.textContent = 'Carregando informações…';
 byId('note-add').hidden = !canContribute();
 try {
  const notes = await api('record-notes?' + new URLSearchParams({key:row.key}));
  if (!profile.open || photoRow?.key !== row.key || sequence !== notesSequence) return;
  status.textContent = notes.length ? '' : 'Nenhuma informação datada cadastrada.';
  for (const note of notes) {
   const item = document.createElement('li');
   const date = document.createElement('small');
   date.textContent = 'Data da informação: ' + observedDate(note.observed_on) + ' · Registrada em ' + savedDate(note.created_at);
   item.append(date, note.body);
   list.append(item);
  }
 } catch (error) {
  if (photoRow?.key === row.key && sequence === notesSequence) status.textContent = error.message;
 }
}
byId('note-add').onclick = () => {
 if (!photoRow || !canContribute()) return;
 noteForm.reset();
 noteForm.elements.namedItem('observed_on').value = localDate();
 byId('note-error').textContent = '';
 noteDialog.showModal();
};
byId('note-cancel').onclick = () => noteDialog.close();
function openClassification(item) {
 classification = item;
 classifyForm.reset();
 classifyForm.elements.namedItem('location').value = item.location || '';
 classifyForm.elements.namedItem('description').value = item.description || '';
 byId('classify-error').textContent = '';
 classifyDialog.showModal();
}
byId('classify-cancel').onclick = () => classifyDialog.close();
noteForm.onsubmit = async event => {
 event.preventDefault();
 const row = photoRow;
 if (!row) return;
 const submit = noteForm.querySelector('button.primary');
 submit.disabled = true;
 try {
  await api('record-notes', {...Object.fromEntries(new FormData(noteForm)), key:row.key});
  noteDialog.close();
  if (photoRow?.key === row.key) showNotes(row);
 } catch (error) { byId('note-error').textContent = error.message; }
 finally { submit.disabled = false; }
};
classifyForm.onsubmit = async event => {
 event.preventDefault();
 const row = photoRow;
 if (!row || !classification) return;
 const submit = classifyForm.querySelector('button.primary');
 submit.disabled = true;
 try {
  await api('tattoo-classification', {...Object.fromEntries(new FormData(classifyForm)), id:classification.id});
  classifyDialog.close();
  if (photoRow?.key === row.key) { showPhotos(row, 'Tatuagem classificada.'); showNotes(row); }
 } catch (error) { byId('classify-error').textContent = error.message; }
 finally { submit.disabled = false; }
};

const backupDialog = byId('backup-dialog');
const backupForm = byId('backup-form');
const restoreForm = byId('restore-form');
const backupStatus = byId('backup-status');
const backupLabels = {fichas:'Fichas', fotos:'Imagens', anotacoes:'Anotações', contas:'Contas', auditoria:'Auditoria'};
for (const form of [backupForm, restoreForm]) {
 const all = form.querySelector('.backup-all');
 const boxes = [...form.querySelectorAll('[name="groups"]')];
 all.onchange = () => { for (const box of boxes) box.checked = all.checked; };
 for (const box of boxes) box.onchange = () => {
  const selected = boxes.filter(item => item.checked).length;
  all.checked = selected === boxes.length;
  all.indeterminate = selected > 0 && !all.checked;
 };
}
byId('backup-open').onclick = () => {
 if (account?.role !== 'admin') return;
 for (const form of [backupForm, restoreForm]) {
  form.reset();
  form.querySelector('.backup-all').indeterminate = false;
 }
 backupStatus.textContent = '';
 backupDialog.showModal();
};
backupForm.onsubmit = async event => {
 event.preventDefault();
 const groups = new FormData(backupForm).getAll('groups');
 if (!groups.length) { backupStatus.textContent = 'Selecione pelo menos um grupo.'; return; }
 const submit = backupForm.querySelector('button');
 submit.disabled = true;
 backupStatus.textContent = 'Preparando backup…';
 try {
  const response = await fetch('/api/backup/download', {method:'POST',
   headers:{'Content-Type':'application/json','X-Painel-Request':'1',...sessionHeaders()}, body:JSON.stringify({groups})});
  if (!response.ok) {
   if (response.status === 401) leavePanel();
   const failure = await response.json().catch(() => ({}));
   throw new Error(failure.error || 'Falha ao gerar o backup.');
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = 'registro-backup-' + localDate() + '.jsonl.gz';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  backupStatus.textContent = 'Backup gerado.';
 } catch (error) {
  backupStatus.textContent = error.message;
 } finally { submit.disabled = false; }
};
restoreForm.onsubmit = async event => {
 event.preventDefault();
 const data = new FormData(restoreForm);
 if (!data.getAll('groups').length) { backupStatus.textContent = 'Selecione pelo menos um grupo.'; return; }
 if (data.get('archive').size > 23 * 1024 * 1024) {
  backupStatus.textContent = 'Para backups acima de 23 MB, use a restauração no console descrita no manual.';
  return;
 }
 if (!confirm('Restaurar os grupos selecionados deste arquivo?')) return;
 const submit = restoreForm.querySelector('button');
 submit.disabled = true;
 backupStatus.textContent = 'Restaurando…';
 try {
  const result = await api('backup/restore', data);
  resetExcelSelection();
  if (!byId('management').hidden) await refresh();
  backupStatus.textContent = Object.entries(result).map(([group, count]) =>
   backupLabels[group] + ': ' + count.restaurados + ' restaurado(s), ' + count.mantidos + ' já existente(s)'
  ).join(' · ');
 } catch (error) { backupStatus.textContent = error.message; }
 finally { submit.disabled = false; }
};
