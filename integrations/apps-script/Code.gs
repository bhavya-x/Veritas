/**
 * Veritas bridge — runs inside the club's own Google account (the club mail address).
 *
 * It pushes new mail (with attachments), Drive files and later edits, Sheets (read row by row,
 * exactly as displayed), Calendar events and Meet transcripts to Veritas. It also sends replies
 * to members who mailed the club address a question.
 *
 * Why Apps Script: it runs as the account owner, so there is no OAuth app to verify and no
 * refresh token that expires every 7 days. Google shows an "unverified app" screen once, when you
 * first authorise your own script; choose Advanced → Go to Veritas bridge.
 *
 * Setup (5 minutes): see /connect/google in Veritas. In short:
 *   1. script.google.com → New project, signed in as the club account. Paste this file and appsscript.json.
 *   2. Project Settings → Script properties: VERITAS_URL, VERITAS_TOKEN (shown in Veritas),
 *      optionally DRIVE_FOLDER_IDS (comma separated), CALENDAR_ID, MEET_FOLDER_ID.
 *   3. Run `install` once and accept the permissions.
 *
 * Quotas (consumer gmail.com account): triggers may run 90 minutes a day in total. A run that finds
 * nothing takes about a second, so a one-minute trigger uses roughly 25–40 minutes a day.
 * Drive and Calendar are checked every tenth run. Once a week it saves a full export into a Drive folder
 * named "Veritas backups" and keeps the last eight.
 */

var MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024;
var BATCH = 25;

function props_() { return PropertiesService.getScriptProperties(); }
function cfg_(k, d) { var v = props_().getProperty(k); return v === null || v === '' ? d : v; }

function install() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('sync').timeBased().everyMinutes(1).create();
  if (!cfg_('LAST_MAIL', null)) props_().setProperty('LAST_MAIL', String(Date.now() - 2 * 24 * 3600 * 1000));
  if (!cfg_('LAST_DRIVE', null)) props_().setProperty('LAST_DRIVE', new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString());
  sync();
}

function sync() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    wake_();
    var run = Number(cfg_('RUNS', '0')) + 1;
    props_().setProperty('RUNS', String(run));
    syncMail_();
    if (run % 10 === 0) { syncDrive_(); syncCalendar_(); }
    if (run % 60 === 0) backupWeekly_();
  } finally {
    lock.releaseLock();
  }
}

// A free host may be asleep. The first request wakes it; we wait for it before pushing.
function wake_() {
  var url = cfg_('VERITAS_URL', '').replace(/\/$/, '');
  for (var i = 0; i < 3; i++) {
    try {
      var r = UrlFetchApp.fetch(url + '/hooks/ping', { muteHttpExceptions: true });
      if (r.getResponseCode() === 200) return true;
    } catch (e) { /* retry */ }
    Utilities.sleep(5000);
  }
  return false;
}

function push_(items) {
  if (!items.length) return { ok: true, replies: [] };
  var url = cfg_('VERITAS_URL', '').replace(/\/$/, '') + '/hooks/apps-script';
  var r = UrlFetchApp.fetch(url, {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { Authorization: 'Bearer ' + cfg_('VERITAS_TOKEN', '') },
    payload: JSON.stringify({ items: items })
  });
  if (r.getResponseCode() !== 200) throw new Error('Veritas answered ' + r.getResponseCode() + ': ' + r.getContentText().slice(0, 200));
  return JSON.parse(r.getContentText());
}

// ---------------------------------------------------------------- mail
function syncMail_() {
  var since = Number(cfg_('LAST_MAIL', String(Date.now() - 24 * 3600 * 1000)));
  var after = Math.floor((since - 10 * 60 * 1000) / 1000);   // ten-minute overlap; Veritas ignores repeats
  var threads = GmailApp.search('after:' + after + ' -in:chats -in:spam -in:trash', 0, 30);
  if (!threads.length) return;
  var newest = since, batch = [];
  threads.forEach(function (th) {
    th.getMessages().forEach(function (m) {
      var t = m.getDate().getTime();
      if (t < since - 10 * 60 * 1000) return;
      newest = Math.max(newest, t);
      batch.push(mailItem_(m));
    });
  });
  for (var i = 0; i < batch.length; i += BATCH) {
    var res = push_(batch.slice(i, i + BATCH));
    (res.replies || []).forEach(function (rep) {
      try { GmailApp.getMessageById(rep.messageId).reply(rep.body); } catch (e) { console.warn('reply failed ' + e); }
    });
  }
  props_().setProperty('LAST_MAIL', String(newest));
}

function mailItem_(m) {
  var atts = [];
  m.getAttachments({ includeInlineImages: false }).slice(0, 10).forEach(function (a) {
    if (a.getSize() <= MAX_ATTACHMENT_BYTES) {
      atts.push({ name: a.getName(), type: a.getContentType(), base64: Utilities.base64Encode(a.getBytes()) });
    }
  });
  return {
    kind: 'mail', id: m.getId(), threadId: m.getThread().getId(), date: m.getDate().toISOString(),
    from: m.getFrom(), to: m.getTo(), cc: m.getCc(), subject: m.getSubject(), body: m.getPlainBody(), attachments: atts
  };
}

// ---------------------------------------------------------------- Drive, Sheets, Meet transcripts
function syncDrive_() {
  var ids = cfg_('DRIVE_FOLDER_IDS', '').split(',').map(function (s) { return s.trim(); }).filter(String);
  var meet = cfg_('MEET_FOLDER_ID', '');
  if (meet) ids.push(meet);
  if (!ids.length) return;
  var since = cfg_('LAST_DRIVE', new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString());
  var started = new Date().toISOString(), batch = [];
  ids.forEach(function (folderId) {
    var it = DriveApp.searchFiles("'" + folderId + "' in parents and modifiedDate > '" + since + "' and trashed = false");
    while (it.hasNext() && batch.length < 40) {
      var f = it.next();
      var item = fileItem_(f, folderId === meet);
      if (item) batch.push(item);
    }
  });
  for (var i = 0; i < batch.length; i += 5) push_(batch.slice(i, i + 5));
  props_().setProperty('LAST_DRIVE', started);
}

function fileItem_(f, isMeet) {
  var base = { id: f.getId(), name: f.getName(), modified: f.getLastUpdated().toISOString(), url: f.getUrl() };
  try { var o = f.getOwner(); if (o) { base.owner = o.getName(); base.ownerEmail = o.getEmail(); } } catch (e) {}
  var mime = f.getMimeType();
  if (mime === MimeType.GOOGLE_DOCS) {
    base.kind = isMeet || /transcript/i.test(f.getName()) ? 'transcript' : 'file';
    base.text = DocumentApp.openById(f.getId()).getBody().getText();
    return base;
  }
  if (mime === MimeType.GOOGLE_SHEETS) {
    base.kind = 'sheet';
    // Display values: the figures exactly as people see them in the sheet, row by row.
    base.sheets = SpreadsheetApp.openById(f.getId()).getSheets().map(function (sh) {
      var rng = sh.getDataRange();
      return { name: sh.getName(), rows: rng.getNumRows() > 2000 ? [] : rng.getDisplayValues() };
    });
    return base;
  }
  if (f.getSize() > MAX_ATTACHMENT_BYTES) return null;
  base.kind = 'file';
  base.base64 = Utilities.base64Encode(f.getBlob().getBytes());
  return base;
}

// ---------------------------------------------------------------- Calendar
function syncCalendar_() {
  var cal = cfg_('CALENDAR_ID', '') ? CalendarApp.getCalendarById(cfg_('CALENDAR_ID', '')) : CalendarApp.getDefaultCalendar();
  if (!cal) return;
  var since = new Date(cfg_('LAST_CAL', new Date(Date.now() - 30 * 24 * 3600 * 1000).toISOString()));
  var now = new Date();
  var events = cal.getEvents(new Date(now.getTime() - 60 * 24 * 3600 * 1000), new Date(now.getTime() + 240 * 24 * 3600 * 1000));
  var batch = events.filter(function (e) { return e.getLastUpdated() > since; }).slice(0, 40).map(function (e) {
    return {
      kind: 'event', id: e.getId() + ':' + e.getStartTime().getTime(), title: e.getTitle(), start: e.getStartTime().toISOString(),
      end: e.getEndTime().toISOString(), allDay: e.isAllDayEvent(), location: e.getLocation(), description: e.getDescription(),
      attendees: e.getGuestList().map(function (g) { return g.getEmail(); })
    };
  });
  for (var i = 0; i < batch.length; i += BATCH) push_(batch.slice(i, i + BATCH));
  props_().setProperty('LAST_CAL', now.toISOString());
}

// ---------------------------------------------------------------- weekly backup into the club's Drive
function backupWeekly_() {
  var last = Number(cfg_('LAST_BACKUP', '0'));
  if (Date.now() - last < 7 * 24 * 3600 * 1000) return;
  var url = cfg_('VERITAS_URL', '').replace(/\/$/, '') + '/hooks/backup';
  var r = UrlFetchApp.fetch(url, { muteHttpExceptions: true, headers: { Authorization: 'Bearer ' + cfg_('VERITAS_TOKEN', '') } });
  if (r.getResponseCode() !== 200) return;
  var folders = DriveApp.getFoldersByName('Veritas backups');
  var folder = folders.hasNext() ? folders.next() : DriveApp.createFolder('Veritas backups');
  folder.createFile(r.getBlob().setName('veritas-' + Utilities.formatDate(new Date(), 'Asia/Kolkata', 'yyyy-MM-dd') + '.zip'));
  var files = [], it = folder.getFiles();
  while (it.hasNext()) files.push(it.next());
  files.sort(function (a, b) { return b.getDateCreated() - a.getDateCreated(); });
  files.slice(8).forEach(function (f) { f.setTrashed(true); });     // keep the last eight weeks
  props_().setProperty('LAST_BACKUP', String(Date.now()));
}
