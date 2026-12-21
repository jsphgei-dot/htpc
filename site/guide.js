// Builds the side menu, the route from Get Started, the Continue buttons, copy buttons and the share checker
'use strict';

var routeKey = 'htpcGuideRoute';

var guidePages = [
  { href: 'index.html', title: 'Home', section: 'Start here' },
  { href: 'get-started.html', title: 'Get started', section: 'Start here' },
  { href: 'share-linux.html', title: 'Share your games from Linux', section: 'Share your games' },
  { href: 'share-windows.html', title: 'Share your games from Windows', section: 'Share your games' },
  { href: 'share-nas.html', title: 'Share your games from a NAS', section: 'Share your games' },
  { href: 'tailscale.html', title: 'Connect your homes with Tailscale', section: 'Set up HTPC clients' },
  { href: 'install-bazzite.html', title: 'Install HTPC Suite on Bazzite', section: 'Set up HTPC clients' },
  { href: 'install-fedora.html', title: 'Install HTPC Suite on Fedora', section: 'Set up HTPC clients' },
  { href: 'install-mint.html', title: 'Install HTPC Suite on Linux Mint', section: 'Set up HTPC clients' },
  { href: 'install-windows.html', title: 'Install HTPC Suite on Windows', section: 'Set up HTPC clients' },
  { href: 'connect-share.html', title: 'Connect to your games', section: 'Set up HTPC clients' },
  { href: 'phone-android.html', title: 'Phone screen on Android', section: 'Phone screen' },
  { href: 'phone-iphone.html', title: 'Phone screen on iPhone', section: 'Phone screen' },
  { href: 'first-game.html', title: 'Play your first game', section: 'Finish' },
  { href: 'done.html', title: 'You are set up', section: 'Finish' },
  { href: 'share-checker.html', title: 'Share checker', section: 'Help' },
  { href: 'troubleshooting.html', title: 'Troubleshooting', section: 'Help' }
];

function currentPage() {
  var pathParts = window.location.pathname.split('/');
  var fileName = pathParts[pathParts.length - 1];
  if (fileName === '') {
    return 'index.html';
  }
  return fileName;
}

function findPage(href) {
  for (var pageIndex = 0; pageIndex < guidePages.length; pageIndex++) {
    if (guidePages[pageIndex].href === href) {
      return guidePages[pageIndex];
    }
  }
  return null;
}

function loadRoute() {
  var route = null;
  try {
    route = JSON.parse(window.localStorage.getItem(routeKey));
  } catch (readError) {
    return null;
  }
  if (route && !route.connect) {
    route.connect = route.games === 'nas' ? 'typed' : 'file';
  }
  if (route && !route.couchOs) {
    route.couchOs = route.couchPc === 'windows' ? 'windows' : 'linux';
  }
  return route;
}

function saveRoute(route) {
  try {
    window.localStorage.setItem(routeKey, JSON.stringify(route));
  } catch (saveError) {
    return;
  }
}

// The pages a route goes through, in order
function routeSteps(route) {
  var steps = [];
  if (route.shareReady !== 'yes') {
    if (route.games === 'nas') {
      steps.push('share-nas.html');
    } else if (route.sharePc === 'windows') {
      steps.push('share-windows.html');
    } else {
      steps.push('share-linux.html');
    }
  }
  if (route.sameHome === 'no') {
    steps.push('tailscale.html');
  }
  if (findPage('install-' + route.couchPc + '.html')) {
    steps.push('install-' + route.couchPc + '.html');
  } else {
    steps.push('install-linux.html');
  }
  steps.push('connect-share.html');
  if (route.phone === 'android') {
    steps.push('phone-android.html');
  } else if (route.phone === 'iphone') {
    steps.push('phone-iphone.html');
  }
  steps.push('first-game.html');
  steps.push('done.html');
  return steps;
}

function buildSidebar(route) {
  var sidebar = document.getElementById('sidebar');
  if (!sidebar) {
    return;
  }
  var stepsOnRoute = route ? routeSteps(route) : [];
  var here = currentPage();
  var lastSection = '';
  var list = null;
  for (var pageIndex = 0; pageIndex < guidePages.length; pageIndex++) {
    var page = guidePages[pageIndex];
    if (page.section !== lastSection) {
      var heading = document.createElement('p');
      heading.className = 'nav-section';
      heading.textContent = page.section;
      sidebar.appendChild(heading);
      list = document.createElement('ul');
      sidebar.appendChild(list);
      lastSection = page.section;
    }
    var item = document.createElement('li');
    var link = document.createElement('a');
    link.href = page.href;
    link.textContent = page.title;
    if (page.href === here) {
      link.setAttribute('aria-current', 'page');
    }
    if (stepsOnRoute.indexOf(page.href) !== -1) {
      link.className = 'on-route';
      link.title = 'On your route';
    }
    item.appendChild(link);
    list.appendChild(item);
  }
}

function buildContinue(route) {
  var holder = document.getElementById('continue');
  if (!holder) {
    return;
  }
  var here = currentPage();
  var link = document.createElement('a');
  link.className = 'continue-button';
  if (!route) {
    if (here === 'get-started.html') {
      return;
    }
    link.href = 'get-started.html';
    link.textContent = 'Choose your setup in Get started';
    holder.appendChild(link);
    return;
  }
  var steps = routeSteps(route);
  var stepIndex = steps.indexOf(here);
  if (stepIndex === -1) {
    link.href = steps[0];
    link.textContent = 'Back to your route: ' + findPage(steps[0]).title;
    holder.appendChild(link);
    return;
  }
  var progress = document.createElement('p');
  progress.className = 'progress';
  progress.textContent = 'Step ' + (stepIndex + 1) + ' of ' + steps.length + ' on your route';
  holder.appendChild(progress);
  if (stepIndex + 1 < steps.length) {
    var nextPage = findPage(steps[stepIndex + 1]);
    link.href = nextPage.href;
    link.textContent = 'Continue to ' + nextPage.title;
    holder.appendChild(link);
  }
}

// Shows the parts of a page that fit the route, like data-show="couchPc=fedora"
function applyRouteToPage(route) {
  var conditional = document.querySelectorAll('[data-show]');
  for (var elementIndex = 0; elementIndex < conditional.length; elementIndex++) {
    var element = conditional[elementIndex];
    var condition = element.getAttribute('data-show').split('=');
    var wanted = condition[1].split('|');
    if (route && wanted.indexOf(route[condition[0]]) === -1) {
      element.hidden = true;
    }
  }
}

function copyText(button, text) {
  var status = document.getElementById('copy-status');
  function reportCopied() {
    button.textContent = 'Copied';
    if (status) {
      status.textContent = 'Copied to the clipboard';
    }
    window.setTimeout(function resetLabel() {
      button.textContent = 'Copy';
    }, 2000);
  }
  function copyWithSelection() {
    var holder = document.createElement('textarea');
    holder.value = text;
    holder.setAttribute('readonly', '');
    holder.className = 'visually-hidden';
    document.body.appendChild(holder);
    holder.select();
    var copied = false;
    try {
      copied = document.execCommand('copy');
    } catch (copyError) {
      copied = false;
    }
    document.body.removeChild(holder);
    button.focus();
    if (copied) {
      reportCopied();
    } else {
      button.textContent = 'Select and copy it';
    }
  }
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(reportCopied, copyWithSelection);
  } else {
    copyWithSelection();
  }
}

function addCopyButtons() {
  var blocks = document.querySelectorAll('pre > code, .copy-this');
  for (var blockIndex = 0; blockIndex < blocks.length; blockIndex++) {
    addCopyButton(blocks[blockIndex]);
  }
  var status = document.createElement('p');
  status.id = 'copy-status';
  status.className = 'visually-hidden';
  status.setAttribute('aria-live', 'polite');
  document.body.appendChild(status);
}

function addCopyButton(block) {
  var textToCopy = block.textContent.trim();
  var button = document.createElement('button');
  button.type = 'button';
  button.className = 'copy-button';
  button.textContent = 'Copy';
  button.setAttribute('aria-label', 'Copy ' + (block.getAttribute('data-label') || 'this command'));
  button.addEventListener('click', function copyBlock() {
    copyText(button, textToCopy);
  });
  var container = block.tagName === 'CODE' ? block.parentNode : block;
  container.classList.add('has-copy');
  container.appendChild(button);
}

function showQuestion(questionId, shown) {
  var question = document.getElementById(questionId);
  question.hidden = !shown;
  var questionInputs = question.querySelectorAll('input');
  for (var inputIndex = 0; inputIndex < questionInputs.length; inputIndex++) {
    questionInputs[inputIndex].required = shown;
  }
}

function showSharePcQuestion(form) {
  var gamesChoice = form.querySelector('input[name="games"]:checked');
  var readyChoice = form.querySelector('input[name="shareReady"]:checked');
  var onNas = gamesChoice && gamesChoice.value === 'nas';
  var shareReady = readyChoice && readyChoice.value === 'yes';
  var onThisPc = gamesChoice && gamesChoice.value === 'this-pc';
  showQuestion('share-pc-question', !onNas && !onThisPc && !shareReady);
  showQuestion('connect-question', shareReady);
  var osChoice = form.querySelector('input[name="couchOs"]:checked');
  showQuestion('linux-question', osChoice !== null && osChoice.value === 'linux');
}

function setUpPicker(route) {
  var form = document.getElementById('route-picker');
  if (!form) {
    return;
  }
  if (route) {
    var names = Object.keys(route);
    for (var nameIndex = 0; nameIndex < names.length; nameIndex++) {
      var saved = form.querySelector('input[name="' + names[nameIndex] + '"][value="' + route[names[nameIndex]] + '"]');
      if (saved) {
        saved.checked = true;
      }
    }
  }
  showSharePcQuestion(form);
  form.addEventListener('change', function updateQuestions() {
    showSharePcQuestion(form);
  });
  form.addEventListener('submit', function startRoute(submitEvent) {
    submitEvent.preventDefault();
    var newRoute = {};
    var fields = ['shareReady', 'games', 'sharePc', 'connect', 'couchOs', 'couchPc', 'sameHome', 'phone'];
    for (var fieldIndex = 0; fieldIndex < fields.length; fieldIndex++) {
      var checked = form.querySelector('input[name="' + fields[fieldIndex] + '"]:checked');
      newRoute[fields[fieldIndex]] = checked ? checked.value : '';
    }
    if (newRoute.couchOs === 'windows') {
      newRoute.couchPc = 'windows';
    }
    if (newRoute.games === 'this-pc') {
      newRoute.sharePc = newRoute.couchPc === 'windows' ? 'windows' : 'linux';
    }
    if (newRoute.shareReady !== 'yes') {
      newRoute.connect = newRoute.games === 'nas' ? 'typed' : 'file';
    }
    saveRoute(newRoute);
    window.location.href = routeSteps(newRoute)[0];
  });
}

// Classic zip password decryption, enough to read the htpc-share.zip that share-setup writes
var crcTable = makeCrcTable();

function makeCrcTable() {
  var table = new Uint32Array(256);
  for (var entry = 0; entry < 256; entry++) {
    var value = entry;
    for (var bit = 0; bit < 8; bit++) {
      if (value & 1) {
        value = 0xEDB88320 ^ (value >>> 1);
      } else {
        value = value >>> 1;
      }
    }
    table[entry] = value >>> 0;
  }
  return table;
}

function crcUpdate(crc, byteValue) {
  return (crcTable[(crc ^ byteValue) & 0xFF] ^ (crc >>> 8)) >>> 0;
}

function updateKeys(keys, byteValue) {
  keys[0] = crcUpdate(keys[0], byteValue);
  keys[1] = (Math.imul((keys[1] + (keys[0] & 0xFF)) >>> 0, 134775813) + 1) >>> 0;
  keys[2] = crcUpdate(keys[2], keys[1] >>> 24);
}

function readShareZip(buffer, password) {
  var bytes = new Uint8Array(buffer);
  var view = new DataView(buffer);
  var passwordBytes = new TextEncoder().encode(password);
  var offset = 0;
  while (offset + 30 <= bytes.length && view.getUint32(offset, true) === 0x04034B50) {
    var flags = view.getUint16(offset + 6, true);
    var method = view.getUint16(offset + 8, true);
    var crc = view.getUint32(offset + 14, true);
    var packedSize = view.getUint32(offset + 18, true);
    var nameLength = view.getUint16(offset + 26, true);
    var extraLength = view.getUint16(offset + 28, true);
    var name = new TextDecoder().decode(bytes.subarray(offset + 30, offset + 30 + nameLength));
    var dataStart = offset + 30 + nameLength + extraLength;
    if (name === 'htpc-share.json') {
      if (!(flags & 1) || method !== 0) {
        throw new Error('not-share-file');
      }
      var keys = [0x12345678, 0x23456789, 0x34567890];
      for (var passwordIndex = 0; passwordIndex < passwordBytes.length; passwordIndex++) {
        updateKeys(keys, passwordBytes[passwordIndex]);
      }
      var plain = new Uint8Array(packedSize);
      for (var position = 0; position < packedSize; position++) {
        var temp = (keys[2] | 2) & 0xFFFF;
        var plainByte = bytes[dataStart + position] ^ ((Math.imul(temp, temp ^ 1) >>> 8) & 0xFF);
        plain[position] = plainByte;
        updateKeys(keys, plainByte);
      }
      if (plain[11] !== (crc >>> 24)) {
        throw new Error('wrong-password');
      }
      return JSON.parse(new TextDecoder().decode(plain.subarray(12)));
    }
    offset = dataStart + packedSize;
  }
  throw new Error('not-share-file');
}

function shareProblem(details) {
  if (!details.server || !details.share || !details.username) {
    return 'Enter the server, the share name and the user name.';
  }
  if (!/^[A-Za-z0-9._-]+$/.test(details.server) || !/^[A-Za-z0-9 ._$-]+$/.test(details.share)) {
    return 'The server or share name has characters a network path can\'t use. Use letters, numbers, dots and hyphens.';
  }
  if (!/^[A-Za-z0-9._@\\-]+$/.test(details.username)) {
    return 'The user name can only have letters, numbers and the characters . _ @ \\ -';
  }
  return '';
}

function setUpChecker() {
  var checker = document.getElementById('share-checker');
  if (!checker) {
    return;
  }
  var fileInput = document.getElementById('share-file');
  var passwordInput = document.getElementById('share-file-password');
  var openButton = document.getElementById('open-share-file');
  var fileMessage = document.getElementById('share-file-message');
  var detailsForm = document.getElementById('share-details');
  var result = document.getElementById('share-result');

  function showFileMessage(text) {
    fileMessage.textContent = text;
    fileMessage.hidden = text === '';
  }

  function openShareFile() {
    if (!fileInput.files.length) {
      showFileMessage('Error: choose the htpc-share.zip that share-setup made.');
      return;
    }
    var reader = new FileReader();
    reader.addEventListener('load', function fileLoaded() {
      try {
        var details = readShareZip(reader.result, passwordInput.value.trim());
        var fieldNames = ['server', 'share', 'username'];
        for (var fieldIndex = 0; fieldIndex < fieldNames.length; fieldIndex++) {
          detailsForm.elements[fieldNames[fieldIndex]].value = details[fieldNames[fieldIndex]] || '';
        }
        showFileMessage('');
        showResult();
      } catch (readError) {
        if (readError.message === 'wrong-password') {
          showFileMessage('Error: that password doesn\'t open the share file. Check it and try again.');
        } else {
          showFileMessage('Error: that isn\'t a share file from share-setup. Choose the htpc-share.zip it made.');
        }
      }
    });
    reader.readAsArrayBuffer(fileInput.files[0]);
  }

  function showResult() {
    var details = {
      server: detailsForm.elements.server.value.trim().replace(/^[\\/]+/, ''),
      share: detailsForm.elements.share.value.trim().replace(/^[\\/]+/, ''),
      username: detailsForm.elements.username.value.trim()
    };
    var problem = shareProblem(details);
    var resultMessage = document.getElementById('share-result-message');
    if (problem) {
      resultMessage.textContent = 'Error: ' + problem;
      resultMessage.hidden = false;
      result.hidden = true;
      return;
    }
    resultMessage.hidden = true;
    var values = {
      server: details.server,
      share: details.share,
      user: details.username,
      plainuser: details.username.split('\\').pop()
    };
    function fillValue(match, name) {
      return values[name];
    }
    var fillIns = result.querySelectorAll('[data-fill]');
    for (var fillIndex = 0; fillIndex < fillIns.length; fillIndex++) {
      var fill = fillIns[fillIndex].getAttribute('data-fill');
      fillIns[fillIndex].textContent = fill.replace(/\{(\w+)\}/g, fillValue);
    }
    var onTailscale = /^100\./.test(details.server) || details.server.indexOf('.') === -1;
    document.getElementById('tailscale-hint').hidden = !onTailscale;
    result.hidden = false;
  }

  openButton.addEventListener('click', openShareFile);
  detailsForm.addEventListener('submit', function checkDetails(submitEvent) {
    submitEvent.preventDefault();
    showResult();
  });
}

function startGuide() {
  var route = loadRoute();
  buildSidebar(route);
  applyRouteToPage(route);
  buildContinue(route);
  addCopyButtons();
  setUpPicker(route);
  setUpChecker();
}

document.addEventListener('DOMContentLoaded', startGuide);
