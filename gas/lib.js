/** コードの版。GitHub の Releases / CHANGELOG.md と突き合わせる */
var VERSION = '1.2.0';

/** 手順メールに載せる、PC からの端末自動設定コマンド。 */
function buildProvisionCommand_(url, token) {
  url = String(url || '');
  token = String(token || '');
  if (!/\/exec$/.test(url) || !token.trim()) return '';
  // シェルによって展開や引用符の解釈が変わる値は、手作業の手順に任せる。
  var unsafe = /["“”$`\\!%\x00-\x1f\x7f]/;
  if (unsafe.test(url) || unsafe.test(token)) return '';
  var tokenOption = token.charAt(0) === '-' ? '--token=' : '--token ';
  return 'python tools/provision_phone.py --url "' + url + '" ' + tokenOption + '"' + token +
    '" --device "<端末名>" --sim1 "<SIM名>"';
}

/**
 * SmsForwarder の [card_slot]（"SIM1_a" / "SIM2" など）から備考（ニックネーム）だけを取り出す。
 * 備考が無ければ "SIM1" のようにスロット名をそのまま返す。
 */
function simName_(raw) {
  var s = String(raw || '').trim();
  if (!s) return '';
  var m = s.match(/^(SIM\s*\d)\s*[_:\-\s]\s*(.+)$/i);
  if (m) return m[2].trim();
  return s;
}

function judge_(sms, rules) {
  // 本文が空（空白・改行だけを含む）のものは MMS の着信通知など。filter より先に捨てる
  if (sms.body !== undefined && String(sms.body || '').trim() === '') {
    return { pass: false, reason: 'empty-body' };
  }
  var allows = rules.filter(function (r) { return r.type === 'allow'; });
  var denies = rules.filter(function (r) { return r.type === 'deny'; });

  for (var i = 0; i < denies.length; i++) {
    if (matchRule_(denies[i], sms)) {
      return { pass: false, reason: 'deny:' + denies[i].pattern };
    }
  }
  if (allows.length === 0) {
    return { pass: true, reason: 'no-allow-rules' };
  }
  for (var j = 0; j < allows.length; j++) {
    if (matchRule_(allows[j], sms)) {
      return { pass: true, reason: 'allow:' + allows[j].pattern };
    }
  }
  return { pass: false, reason: 'no-allow-match' };
}

function matchRule_(rule, sms) {
  var target = sms[rule.field];
  if (target === undefined) return false;
  try {
    return new RegExp(rule.pattern, 'i').test(String(target));
  } catch (_) {
    return false;
  }
}

function parseRuleRows_(values) {
  var rules = [];
  for (var i = 1; i < values.length; i++) {
    var row = values[i];
    var type = String(row[0] || '').trim().toLowerCase();
    var field = String(row[1] || '').trim().toLowerCase();
    var pattern = String(row[2] || '').trim();
    if (!type || !field || !pattern) continue;
    if (type !== 'allow' && type !== 'deny') continue;
    if (['from', 'body', 'device', 'sim'].indexOf(field) < 0) continue;
    rules.push({ type: type, field: field, pattern: pattern });
  }
  return rules;
}

function parseRequest_(e) {
  if (!e || !e.postData || !e.postData.contents) {
    throw new Error('empty body');
  }
  var raw = e.postData.contents;
  try {
    return JSON.parse(raw);
  } catch (_) {
    return e.parameter || {};
  }
}

function sanitizeMimeHeader_(value) {
  return String(value || '').replace(/[\r\n]+/g, ' ').trim();
}

function normalizeCrlf_(value) {
  return String(value || '').replace(/\r\n|\r|\n/g, '\r\n');
}

function encodeMimeSubject_(subject, encodeBase64) {
  return '=?UTF-8?B?' + encodeBase64(sanitizeMimeHeader_(subject)) + '?=';
}

function buildTextMime_(to, subject, body, encodeBase64, refs) {
  var headers = [
    'To: ' + sanitizeMimeHeader_(to),
    'Subject: ' + encodeMimeSubject_(subject, encodeBase64),
  ];
  if (refs && refs.inReplyTo) headers.push('In-Reply-To: ' + sanitizeMimeHeader_(refs.inReplyTo));
  if (refs && refs.references) headers.push('References: ' + sanitizeMimeHeader_(refs.references));
  return headers.concat([
    'MIME-Version: 1.0',
    'Content-Type: text/plain; charset=UTF-8',
    'Content-Transfer-Encoding: 8bit',
    '',
    normalizeCrlf_(body)
  ]).join('\r\n');
}

/**
 * カンマ（全角・読点も可）区切りの宛先入力を配列にする。空なら []、1件でも不正なら null
 */
function parseRecipients_(input) {
  var list = String(input || '').split(/[,，、]/).map(function (s) { return s.trim(); })
    .filter(function (s) { return s; });
  var ok = list.every(function (s) { return /^[^\s@,<>"]+@[^\s@,<>"]+\.[^\s@,<>"]+$/.test(s); });
  return ok ? list : null;
}

function buildMultipartMime_(to, subject, plain, html, boundary, encodeBase64) {
  var safeBoundary = sanitizeMimeHeader_(boundary).replace(/["\\]/g, '');
  return [
    'To: ' + sanitizeMimeHeader_(to),
    'Subject: ' + encodeMimeSubject_(subject, encodeBase64),
    'MIME-Version: 1.0',
    'Content-Type: multipart/alternative; boundary="' + safeBoundary + '"',
    '',
    '--' + safeBoundary,
    'Content-Type: text/plain; charset=UTF-8',
    'Content-Transfer-Encoding: 8bit',
    '',
    normalizeCrlf_(plain),
    '--' + safeBoundary,
    'Content-Type: text/html; charset=UTF-8',
    'Content-Transfer-Encoding: 8bit',
    '',
    normalizeCrlf_(html),
    '--' + safeBoundary + '--'
  ].join('\r\n');
}

// 件名とスレッド記録のキーを決める。
// MMS は端末に本文が届かず、送信元も「940＋連番＋UNIX時刻」の毎回違う ID になる。
// 件名を「[SMS] MMS 端末 SIM」にそろえて Gmail フィルタで拾えるようにし、スレッド記録も端末と SIM ごとに 1 つにする。
// [SMS] を残すのは、件名の [SMS] で転送メールを見分けている既存のフィルタから外れないため。
function isMmsNotice_(sms) {
  return /^940\d{13}$/.test(String(sms.from || '')) && !String(sms.body || '').trim();
}

function mailHeading_(sms) {
  var from = String(sms.from || '');
  if (isMmsNotice_(sms)) {
    var place = String(sms.device || '') + ' ' + String(sms.sim || '');
    var hex = '';
    for (var i = 0; i < place.length; i++) hex += ('000' + place.charCodeAt(i).toString(16)).slice(-4);
    return { subject: '[SMS] MMS ' + place, anchorKey: 'MMS_' + hex };
  }
  return { subject: '[SMS] ' + from, anchorKey: from.replace(/[^A-Za-z0-9]/g, '_') };
}

// 本文を先頭に置き、送信元などは署名区切り（"-- "）の下にまとめる。
// 先頭が本文だと、Gmail の一覧プレビューやスマホの通知に SMS の中身がそのまま出る。
// MMS の通知は本文が空なので、先頭が空白にならないよう一文を入れる。
function mailBody_(sms) {
  var text = isMmsNotice_(sms) ? '（MMS：本文は端末で確認してください）' : String(sms.body || '');
  return [
    text,
    '',
    '-- ',
    '送信元: ' + sms.from,
    '端末: ' + sms.device + ' / SIM: ' + sms.sim,
    '受信: ' + sms.receivedAt,
  ].join('\n');
}

function resolveLabelName_(sms, settings) {
  var mode = String(settings.LABEL_MODE || 'sim').trim().toLowerCase();
  var name = '';
  if (mode === 'sim') name = simName_(sms.sim);
  if (mode === 'device') name = String(sms.device || '').trim();
  if (mode === 'fixed') name = String(settings.LABEL_NAME || '').trim();
  if (!name || mode === 'none') return '';

  var prefix = String(settings.LABEL_PREFIX || '').trim();
  return prefix ? prefix + '/' + name : name;
}

/**
 * 必須項目は表示名の末尾に * が付く。キーへの対応や既存行との照合は、
 * * を除いた素名で行う（星なし旧表記の行もそのまま読める）。
 */
function normalizeSettingName_(name) {
  return String(name || '').trim().replace(/[*＊]+$/, '').trim();
}

var SETTING_KEYS_ = {
  '合言葉': 'TOKEN',
  '転送先アドレス': 'MAIL_TO',
  'ラベルの付け方': 'LABEL_MODE',
  '固定ラベル名': 'LABEL_NAME',
  '親ラベル': 'LABEL_PREFIX',
  'ログの保持行数': 'LOG_MAX_ROWS',
  '未認証も記録する': 'LOG_UNAUTHORIZED',
  'ウェブアプリURL': 'WEB_APP_URL'
};

var SETTING_DISPLAY_VALUES_ = {
  LABEL_MODE: {
    'SIM名': 'sim',
    '端末名': 'device',
    '固定名': 'fixed',
    '付けない': 'none'
  },
  LOG_UNAUTHORIZED: {
    'はい': 'yes',
    'いいえ': 'no'
  }
};

function parseSettingsRows_(rows) {
  var settings = {};
  for (var i = 1; i < rows.length; i++) {
    var item = normalizeSettingName_(rows[i][0]);
    var key = SETTING_KEYS_[item];
    if (!key) continue;

    var value = String(rows[i][1] || '').trim();
    if (key === 'TOKEN' && !value) continue;
    var choices = SETTING_DISPLAY_VALUES_[key];
    if (choices) {
      if (!Object.prototype.hasOwnProperty.call(choices, value)) continue;
      value = choices[value];
    }
    settings[key] = value;
  }
  return settings;
}

function resolveLogMaxRows_(value) {
  var n = Number(value);
  return Number.isSafeInteger(n) && n > 0 ? n : 1000;
}

function logExcessRows_(lastRow, maxRows) {
  return Math.max(0, lastRow - 1 - maxRows);
}

function duplicateFingerprint_(sms) {
  return JSON.stringify(['device', 'sim', 'from', 'body', 'receivedAt'].map(function (key) {
    return String(sms[key] || '');
  }));
}

function resolveSetupToken_(rows, legacyToken, generateToken) {
  for (var i = 1; i < rows.length; i++) {
    if (normalizeSettingName_(rows[i][0]) === '合言葉') {
      return String(rows[i][1] || '').trim() || generateToken();
    }
  }
  return legacyToken || generateToken();
}

/**
 * 利用者が貼り付けた公開ウェブアプリ URL の形式だけを確認する。
 * 公開状態・到達可能性・このスクリプトとの対応は保証しない（疎通確認もしない）。
 */
function isWebAppUrl_(url) {
  return /^https:\/\/script\.google\.com\/macros\/s\/[^/?#\s]+\/exec$/.test(String(url || '').trim());
}
