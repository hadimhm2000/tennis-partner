/* ست یار — رفتارهای کوچک صفحه. همه صفحه‌ها بدون این فایل هم کار می‌کنند. */
(function () {
  'use strict';
  var doc = document;
  doc.documentElement.classList.add('js');
  var $ = function (s, el) { return (el || doc).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || doc).querySelectorAll(s)); };

  var FA = '۰۱۲۳۴۵۶۷۸۹';
  function fa(s) { return String(s).replace(/\d/g, function (d) { return FA[d]; }); }
  function latin(s) {
    return String(s).replace(/[۰-۹]/g, function (d) { return FA.indexOf(d); })
      .replace(/[٠-٩]/g, function (d) { return '٠١٢٣٤٥٦٧٨٩'.indexOf(d); });
  }
  function money(n) { return fa(String(n).replace(/\B(?=(\d{3})+$)/g, '٬')); }

  /* ---------- پنجره تأیید برای کارهای برگشت‌ناپذیر ---------- */
  function confirmDialog(form) {
    var d = doc.createElement('dialog');
    var title = doc.createElement('h2'), text = doc.createElement('p'), row = doc.createElement('div');
    var yes = doc.createElement('button'), no = doc.createElement('button');
    title.id = 'dlg-title'; title.textContent = form.dataset.confirm;
    text.textContent = form.dataset.confirmText || '';
    row.className = 'row';
    yes.type = no.type = 'button';
    yes.className = 'btn btn-danger grow'; yes.textContent = form.dataset.confirmOk || 'تأیید';
    no.className = 'btn btn-line grow'; no.textContent = 'برگشت';
    row.append(yes, no); d.append(title, text, row); d.setAttribute('aria-labelledby', 'dlg-title');
    doc.body.append(d);
    no.onclick = function () { d.close(); };
    yes.onclick = function () { form.dataset.confirmed = '1'; d.close(); form.requestSubmit(form._by); };
    d.addEventListener('click', function (e) { if (e.target === d) d.close(); });
    d.addEventListener('close', function () { d.remove(); });
    d.showModal(); no.focus();
  }

  /* ---------- ارسال فرم: تأیید، سپس جلوگیری از دو بار ارسال ---------- */
  doc.addEventListener('submit', function (e) {
    var form = e.target;
    if (form.dataset.confirm && !form.dataset.confirmed && window.HTMLDialogElement) {
      e.preventDefault(); form._by = e.submitter || undefined; confirmDialog(form); return;
    }
    if (form.dataset.sent) { e.preventDefault(); return; }
    if ((form.method || '').toLowerCase() !== 'post') return;
    form.dataset.sent = '1';
    var b = e.submitter || $('button:not([type=button])', form);
    if (b) b.setAttribute('aria-busy', 'true');
  });
  window.addEventListener('pageshow', function () {
    $$('form[data-sent]').forEach(function (f) { delete f.dataset.sent; delete f.dataset.confirmed; });
    $$('[aria-busy]').forEach(function (b) { b.removeAttribute('aria-busy'); });
  });

  /* ---------- خطای فرم: فوکوس روی اولین فیلد نادرست ---------- */
  var bad = $('[aria-invalid=true]'); if (bad) bad.focus();

  /* ---------- مبلغ: جداکننده هزارگان هنگام تایپ ---------- */
  $$('[data-money]').forEach(function (i) {
    function f() {
      var n = latin(i.value).replace(/\D/g, '').replace(/^0+(?=\d)/, '');
      var fromEnd = i.value.length - (i.selectionStart || 0);
      i.value = n ? money(n) : '';
      if (doc.activeElement === i) { var p = Math.max(0, i.value.length - fromEnd); i.setSelectionRange(p, p); }
    }
    i.addEventListener('input', f); if (i.value) f();
  });
  $$('[data-fill]').forEach(function (b) {
    b.addEventListener('click', function () {
      var i = $(b.dataset.fill); i.value = b.value; i.dispatchEvent(new Event('input')); i.focus();
    });
  });

  /* ---------- تقویم پارتنر ---------- */
  var days = $$('.day');
  days.forEach(function (d) {
    d.addEventListener('click', function () {
      days.forEach(function (x) { x.setAttribute('aria-pressed', String(x === d)); });
      $$('.day-panel').forEach(function (p) { p.classList.toggle('is-open', p.id === d.getAttribute('aria-controls')); });
    });
  });
  var bar = $('[data-picked]');
  if (bar) {
    var idle = bar.textContent;
    var go = $('.buybar .btn');
    var sync = function () {
      var c = $('input[name=slot]:checked');
      bar.textContent = c ? c.dataset.label : idle;
      go.classList.toggle('btn-line', !c);
    };
    doc.addEventListener('change', function (e) { if (e.target.name === 'slot') sync(); });
    sync();
  }
  $$('[data-pick-days]').forEach(function (b) {
    b.addEventListener('click', function () {
      var boxes = $$('input[name=date]'), kind = b.dataset.pickDays;
      boxes.forEach(function (x) {
        x.checked = kind === 'all' || (kind === 'weekend' && x.dataset.weekend === '1') || (kind === 'weekday' && x.dataset.weekend === '0');
      });
    });
  });

  /* ---------- اشتراک لینک بازی ---------- */
  $$('[data-share]').forEach(function (b) {
    if (!navigator.share && b.dataset.share === 'native') { b.hidden = true; return; }
    b.addEventListener('click', function () {
      if (b.dataset.share === 'native') {
        navigator.share({ title: b.dataset.title, text: b.dataset.text, url: b.dataset.url }).catch(function () {});
        return;
      }
      var label = b.textContent, done = function () {
        b.textContent = 'لینک کپی شد'; setTimeout(function () { b.textContent = label; }, 2000);
      };
      if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.url).then(done, function () { window.prompt('لینک بازی', b.dataset.url); });
      else window.prompt('لینک بازی', b.dataset.url);
    });
  });

  /* ---------- شمارش معکوس ---------- */
  $$('[data-until]').forEach(function (el) {
    function tick() {
      var m = Math.round((new Date(el.dataset.until) - Date.now()) / 60000);
      if (m <= 0) { el.textContent = 'ساعت بازی رسیده'; return; }
      var dd = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60), mm = m % 60;
      el.textContent = fa((dd ? dd + ' روز' + (h ? ' و ' + h + ' ساعت' : '') : h ? h + ' ساعت' + (mm ? ' و ' + mm + ' دقیقه' : '') : mm + ' دقیقه') + ' مانده');
      setTimeout(tick, 30000);
    }
    tick();
  });
  var resend = $('[data-resend]');
  if (resend) {
    var left = +resend.dataset.resend, text = resend.textContent;
    (function t() {
      resend.disabled = left > 0;
      resend.textContent = left > 0 ? 'ارسال دوباره تا ' + fa(left) + ' ثانیه دیگر' : text;
      if (left-- > 0) setTimeout(t, 1000);
    })();
  }

  /* ---------- محاسبه کارمزد: همان فرمول app/money.py ---------- */
  var calc = $('#calc-price');
  if (calc) {
    var half = function (n, d) { return Math.floor((n * 2 + d) / (2 * d)); };
    calc.addEventListener('input', function () {
      var p = +latin(calc.value).replace(/\D/g, '').slice(0, 10), fee = half(p * 750, 10000);
      var v = { price: p, fee: fee, pay: p + fee, share: p - fee };
      $$('[data-v]').forEach(function (el) { el.textContent = money(v[el.dataset.v]) + ' تومان'; });
    });
  }

  /* ---------- برگه «شروع» از توپ وسط نوار؛ بدون اسکریپت همان لینک /find باز می‌شود ---------- */
  $$('[data-sheet]').forEach(function (a) {
    var sheet = doc.getElementById(a.dataset.sheet);
    if (!sheet || !sheet.showModal) return;
    a.setAttribute('aria-haspopup', 'dialog');
    a.addEventListener('click', function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault(); sheet.showModal(); a.classList.add('is-open');
    });
    sheet.addEventListener('click', function (e) { if (e.target === sheet) sheet.close(); });
    sheet.addEventListener('close', function () { a.classList.remove('is-open'); });
  });

  /* ---------- رمز عبور: نمایش و سنجش زنده. قواعد همان app/services/passwords.py است ---------- */
  $$('[data-reveal]').forEach(function (b) {
    var input = doc.getElementById(b.dataset.reveal);
    b.hidden = false;
    b.addEventListener('click', function () {
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password'; b.textContent = show ? 'پنهان' : 'نمایش'; input.focus();
    });
  });
  var pw = $('[data-strength]');
  if (pw) {
    var guessable = ['password', 'passw0rd', 'p@ssw0rd', 'qwerty', '123456', 'abcdef', 'abc123', 'iloveyou', 'admin', 'tennis123', 'setyar'];
    var state = $('[data-strength-text]'), meter = $('.strength'), intro = state.textContent;
    var check = function () {
      var v = latin(pw.value), low = v.toLowerCase(), digits = v.replace(/\D/g, ''), tail = pw.dataset.mobile.slice(-7);
      var ok = {
        length: v.length >= pw.minLength,
        case: /[a-z]/.test(v) && /[A-Z]/.test(v),
        digit: digits.length > 0,
        guess: v.length > 0 && !guessable.some(function (g) { return low.indexOf(g) > -1; }) && digits.indexOf(tail) < 0 && new Set(low).size >= 4
      };
      var met = 0;
      $$('[data-rule]').forEach(function (li) { var y = ok[li.dataset.rule]; met += y ? 1 : 0; li.classList.toggle('is-ok', y); });
      var strong = met === 4, level = !v ? 0 : strong ? (/[^A-Za-z0-9]/.test(v) || v.length >= 12 ? 4 : 3) : met >= 3 ? 2 : 1;
      meter.dataset.level = level;
      var text = [intro, 'ضعیف است؛ موردهای تیک‌نخورده را اضافه کنید', 'نزدیک است؛ یک مورد کم دارد', 'این رمز قوی است', 'این رمز خیلی قوی است'][level];
      if (state.textContent !== text) state.textContent = text;
    };
    pw.addEventListener('input', check); check();
  }
  var carry = $('[data-carry-mobile]');
  if (carry) carry.addEventListener('click', function () {
    var m = $('#mobile').value; if (m) carry.href += '&mobile=' + encodeURIComponent(latin(m));
  });

  /* ---------- گفت‌وگو: پیام تازه بدون تازه کردن صفحه ---------- */
  var thread = $('[data-thread]');
  if (thread) {
    var last = thread.lastElementChild; if (last) last.scrollIntoView({ block: 'end' });
    setInterval(function () {
      if (doc.hidden) return;
      fetch(location.pathname, { headers: { Accept: 'text/html' } }).then(function (r) { return r.ok && !r.redirected ? r.text() : ''; }).then(function (t) {
        var next = t && new DOMParser().parseFromString(t, 'text/html').querySelector('[data-thread]');
        if (!next || next.innerHTML === thread.innerHTML) return;
        var more = next.children.length > thread.children.length;
        thread.replaceChildren.apply(thread, Array.prototype.slice.call(next.children));
        if (more) thread.lastElementChild.scrollIntoView({ block: 'end', behavior: 'smooth' });
      }).catch(function () {});
    }, 8000);
  }

  /* ---------- شمار اعلان‌ها ---------- */
  var dot = $('[data-unread]');
  if (dot) {
    var poll = function () {
      if (doc.hidden) return;
      fetch('/notifications/unread-count').then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
        if (!d) return;
        $$('[data-messages]').forEach(function (m) { m.hidden = !d.messages; m.textContent = fa(d.messages > 99 ? '99+' : d.messages); });
        dot.hidden = !d.count; dot.textContent = fa(d.count > 99 ? '99+' : d.count);
        var live = $('[data-unread-text]'), msg = d.count ? fa(d.count) + ' اعلان خوانده‌نشده' : '';
        if (live.textContent !== msg) live.textContent = msg;
      }).catch(function () {});
    };
    setInterval(poll, 30000);
    doc.addEventListener('visibilitychange', poll);
  }

  /* ---------- نصب روی گوشی ---------- */
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    navigator.serviceWorker.register('/sw.js').catch(function () {});
  }
  var install = $('[data-install]'), offer;
  window.addEventListener('beforeinstallprompt', function (e) {
    if (!install) return;
    e.preventDefault(); offer = e; install.hidden = false;
  });
  if (install) install.addEventListener('click', function () { if (offer) { offer.prompt(); install.hidden = true; } });
})();
