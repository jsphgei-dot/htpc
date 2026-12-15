const manifest = {"name":"HTPC Suite"};
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
}
catch {
    api = internalAPIConnection.connect(1, manifest.name);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
if (api._version != API_VERSION) {
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version ${api._version}. Some features may not work.`);
}
const callable = api.callable;
const addEventListener = api.addEventListener;
const removeEventListener = api.removeEventListener;
const toaster = api.toaster;
const definePlugin = (fn) => {
    return (...args) => {
        return fn(...args);
    };
};

var DefaultContext = {
  color: undefined,
  size: undefined,
  className: undefined,
  style: undefined,
  attr: undefined
};
var IconContext = SP_REACT.createContext && /*#__PURE__*/SP_REACT.createContext(DefaultContext);

var _excluded = ["attr", "size", "title"];
function _objectWithoutProperties(e, t) { if (null == e) return {}; var o, r, i = _objectWithoutPropertiesLoose(e, t); if (Object.getOwnPropertySymbols) { var n = Object.getOwnPropertySymbols(e); for (r = 0; r < n.length; r++) o = n[r], -1 === t.indexOf(o) && {}.propertyIsEnumerable.call(e, o) && (i[o] = e[o]); } return i; }
function _objectWithoutPropertiesLoose(r, e) { if (null == r) return {}; var t = {}; for (var n in r) if ({}.hasOwnProperty.call(r, n)) { if (-1 !== e.indexOf(n)) continue; t[n] = r[n]; } return t; }
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
function ownKeys(e, r) { var t = Object.keys(e); if (Object.getOwnPropertySymbols) { var o = Object.getOwnPropertySymbols(e); r && (o = o.filter(function (r) { return Object.getOwnPropertyDescriptor(e, r).enumerable; })), t.push.apply(t, o); } return t; }
function _objectSpread(e) { for (var r = 1; r < arguments.length; r++) { var t = null != arguments[r] ? arguments[r] : {}; r % 2 ? ownKeys(Object(t), true).forEach(function (r) { _defineProperty(e, r, t[r]); }) : Object.getOwnPropertyDescriptors ? Object.defineProperties(e, Object.getOwnPropertyDescriptors(t)) : ownKeys(Object(t)).forEach(function (r) { Object.defineProperty(e, r, Object.getOwnPropertyDescriptor(t, r)); }); } return e; }
function _defineProperty(e, r, t) { return (r = _toPropertyKey(r)) in e ? Object.defineProperty(e, r, { value: t, enumerable: true, configurable: true, writable: true }) : e[r] = t, e; }
function _toPropertyKey(t) { var i = _toPrimitive(t, "string"); return "symbol" == typeof i ? i : i + ""; }
function _toPrimitive(t, r) { if ("object" != typeof t || !t) return t; var e = t[Symbol.toPrimitive]; if (void 0 !== e) { var i = e.call(t, r); if ("object" != typeof i) return i; throw new TypeError("@@toPrimitive must return a primitive value."); } return ("string" === r ? String : Number)(t); }
function Tree2Element(tree) {
  return tree && tree.map((node, i) => /*#__PURE__*/SP_REACT.createElement(node.tag, _objectSpread({
    key: i
  }, node.attr), Tree2Element(node.child)));
}
function GenIcon(data) {
  return props => /*#__PURE__*/SP_REACT.createElement(IconBase, _extends({
    attr: _objectSpread({}, data.attr)
  }, props), Tree2Element(data.child));
}
function IconBase(props) {
  var elem = conf => {
    var attr = props.attr,
      size = props.size,
      title = props.title,
      svgProps = _objectWithoutProperties(props, _excluded);
    var computedSize = size || conf.size || "1em";
    var className;
    if (conf.className) className = conf.className;
    if (props.className) className = (className ? className + " " : "") + props.className;
    return /*#__PURE__*/SP_REACT.createElement("svg", _extends({
      stroke: "currentColor",
      fill: "currentColor",
      strokeWidth: "0"
    }, conf.attr, attr, svgProps, {
      className: className,
      style: _objectSpread(_objectSpread({
        color: props.color || conf.color
      }, conf.style), props.style),
      height: computedSize,
      width: computedSize,
      xmlns: "http://www.w3.org/2000/svg"
    }), title && /*#__PURE__*/SP_REACT.createElement("title", null, title), props.children);
  };
  return IconContext !== undefined ? /*#__PURE__*/SP_REACT.createElement(IconContext.Consumer, null, conf => elem(conf)) : elem(DefaultContext);
}

// THIS FILE IS AUTO GENERATED
function FaGamepad (props) {
  return GenIcon({"attr":{"viewBox":"0 0 640 512"},"child":[{"tag":"path","attr":{"d":"M480.07 96H160a160 160 0 1 0 114.24 272h91.52A160 160 0 1 0 480.07 96zM248 268a12 12 0 0 1-12 12h-52v52a12 12 0 0 1-12 12h-24a12 12 0 0 1-12-12v-52H84a12 12 0 0 1-12-12v-24a12 12 0 0 1 12-12h52v-52a12 12 0 0 1 12-12h24a12 12 0 0 1 12 12v52h52a12 12 0 0 1 12 12zm216 76a40 40 0 1 1 40-40 40 40 0 0 1-40 40zm64-96a40 40 0 1 1 40-40 40 40 0 0 1-40 40z"},"child":[]}]})(props);
}

const getStatus = callable("status");
const syncNow = callable("sync_now");
const resolve = callable("resolve");
const resolveAll = callable("resolve_all");
const updateNow = callable("update_now");
const clearCache = callable("clear_cache");
const setPhone = callable("set_phone");
const setBoth = callable("set_both");
const setGameScreens = callable("set_game_screens");
// melonds/Pokemon Black 2.sav reads as Pokemon Black 2.sav (melonds)
function saveName(key) {
    const parts = key.split("/");
    return `${parts[parts.length - 1]} (${parts[0]})`;
}
function when(seconds) {
    return new Date(seconds * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
function ago(seconds) {
    if (!seconds)
        return "Not yet";
    const minutes = Math.round((Date.now() / 1000 - seconds) / 60);
    if (minutes < 1)
        return "Just now";
    if (minutes < 60)
        return `${minutes} min ago`;
    return when(seconds);
}
function gb(bytes) {
    return `${(bytes / 2 ** 30).toFixed(1)} GB`;
}
function summary(r) {
    if (r.offline)
        return "Can't reach the shared folder. Saves sync when it's back.";
    if (r.errors && r.errors.length)
        return r.errors[r.errors.length - 1];
    const parts = [];
    if (r.pulled && r.pulled.length)
        parts.push(`${r.pulled.length} received`);
    if (r.pushed && r.pushed.length)
        parts.push(`${r.pushed.length} sent`);
    if (r.conflicts && r.conflicts.length)
        parts.push(`${r.conflicts.length} to resolve`);
    return parts.length ? `Saves: ${parts.join(", ")}` : "Saves are up to date";
}
function SavesSection({ saves, busy, run }) {
    if (!saves || !saves.on) {
        return (SP_JSX.jsx(DFL.PanelSection, { title: "Saves", children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "Save sync is off", description: "Turn it on in HTPC Suite on the desktop" }) }) }));
    }
    const conflicts = Object.entries(saves.conflicts || {});
    return (SP_JSX.jsxs(DFL.PanelSection, { title: "Saves", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "Steam account", description: saves.account_name || "Not known yet" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "Last sync", description: saves.pending ? `${ago(saves.last_sync)}, waiting for the shared folder` : ago(saves.last_sync) }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run("sync", async () => {
                        toaster.toast({ title: "HTPC Suite", body: summary(await syncNow()) });
                    }), children: busy === "sync" ? "Syncing..." : "Sync now" }) }), conflicts.map(([key, c]) => (SP_JSX.jsxs("div", { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: saveName(key), description: `This PC: ${when(c.here_time)}. Shared: ${when(c.shared_time)}` }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run(key, async () => { await resolve(key, "here"); }), children: "Keep this PC's" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run(key, async () => { await resolve(key, "shared"); }), children: "Use the shared copy" }) })] }, key))), conflicts.length > 1 && (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run("all", async () => { await resolveAll("here"); }), children: "Keep all from this PC" }) }), SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run("all", async () => { await resolveAll("shared"); }), children: "Use all shared copies" }) })] }))] }));
}
function CacheSection({ stream, busy, run }) {
    if (!stream)
        return null;
    const kept = stream.kept || [];
    const used = kept.reduce((sum, k) => sum + k.size, 0);
    return (SP_JSX.jsxs(DFL.PanelSection, { title: "Game cache", children: [stream.games.length === 0 && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "No game running", description: "A game is copied to this PC when you play it" }) })), stream.games.map((g) => (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: g.game, description: !g.copying ? "Playing from the network (not enough space to copy it)" :
                        g.percent >= 100 ? "Playing from this PC" : `Copying, ${g.percent}% done` }) }, `${g.system}/${g.game}`))), kept.length > 0 && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "Kept on this PC", description: `${gb(used)} of ${gb(stream.limit)} used. Games you chose stay. Of the rest, the oldest go first when a new game needs space.` }) })), kept.map((k) => (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: k.game, description: `${k.chosen ? "Chosen to keep. " : ""}${gb(k.size)}. Last played: ${ago(k.last)}` }) }, `kept/${k.system}/${k.game}`))), kept.length > 0 && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => DFL.showModal(SP_JSX.jsx(DFL.ConfirmModal, { strTitle: "Clear the game cache?", strDescription: "This deletes every game copy kept on this PC, including games you chose to keep. Games that are open keep their copies.", strOKButtonText: "Clear cache", onOK: () => run("clear", async () => { await clearCache(); }) })), children: "Clear cache" }) }))] }));
}
function PhoneSection({ phone, busy, run }) {
    if (!phone)
        return null;
    const where = phone.virtual ? "on a virtual screen" : "on the laptop panel";
    return (SP_JSX.jsxs(DFL.PanelSection, { title: "Phone bottom screen", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "Use the phone", checked: phone.on, disabled: !!busy, description: !phone.on ? "Games use their normal layouts" : phone.sharing ? `Sharing the bottom screen ${where}` : "Starts with the next DS, 3DS or Wii U game", onChange: (on) => run("phone", async () => { await setPhone(on); }) }) }), phone.on && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "Show both screens", checked: phone.both, disabled: !!busy, description: phone.both ? "DS and 3DS games show both screens on the phone, held upright" : "DS and 3DS games show the bottom screen on the phone, held sideways", onChange: (on) => run("both", async () => { await setBoth(on); }) }) })), phone.on && phone.game && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ToggleField, { label: "Both screens for this game", checked: phone.choice ? phone.choice === "both" : phone.both, disabled: !!busy, description: `${phone.game}: ${phone.choice ? "its own choice" : "follows Show both screens"}. Applies the next time it starts`, onChange: (on) => run("game", async () => { await setGameScreens(on === phone.both ? "default" : on ? "both" : "bottom"); }) }) }))] }));
}
function UpdatesSection({ updates, busy, run }) {
    const found = (updates && updates.found) || [];
    return (SP_JSX.jsxs(DFL.PanelSection, { title: "Updates", children: [SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: found.length ? "Updates ready" : "Up to date", description: found.length ? found.join(", ") : "HTPC Suite checks every few hours" }) }), found.length > 0 && (SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.ButtonItem, { layout: "below", disabled: !!busy, onClick: () => run("update", async () => {
                        toaster.toast({ title: "HTPC Suite", body: await updateNow() });
                    }), children: busy === "update" ? "Updating..." : "Update now" }) }))] }));
}
function Content() {
    const [status, setStatus] = SP_REACT.useState(null);
    const [busy, setBusy] = SP_REACT.useState("");
    const refresh = async () => setStatus(await getStatus());
    SP_REACT.useEffect(() => {
        refresh();
        const timer = setInterval(refresh, 3000);
        return () => clearInterval(timer);
    }, []);
    const run = async (what, fn) => {
        setBusy(what);
        try {
            await fn();
        }
        finally {
            setBusy("");
            refresh();
        }
    };
    if (!status) {
        return (SP_JSX.jsx(DFL.PanelSection, { children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "Loading..." }) }) }));
    }
    if (!status.installed) {
        return (SP_JSX.jsx(DFL.PanelSection, { children: SP_JSX.jsx(DFL.PanelSectionRow, { children: SP_JSX.jsx(DFL.Field, { label: "HTPC Suite isn't installed", description: "Run linux/install.sh from the htpc repo" }) }) }));
    }
    return (SP_JSX.jsxs(SP_JSX.Fragment, { children: [SP_JSX.jsx(SavesSection, { saves: status.saves, busy: busy, run: run }), SP_JSX.jsx(CacheSection, { stream: status.stream, busy: busy, run: run }), SP_JSX.jsx(PhoneSection, { phone: status.phone, busy: busy, run: run }), SP_JSX.jsx(UpdatesSection, { updates: status.updates, busy: busy, run: run })] }));
}
var index = definePlugin(() => {
    const onConflicts = addEventListener("conflicts", (keys) => {
        toaster.toast({
            title: "Save conflict",
            body: `Two PCs changed ${keys.map(saveName).join(", ")}. Choose which to keep in the HTPC Suite panel.`,
        });
    });
    const onUpdates = addEventListener("updates", (found) => {
        toaster.toast({
            title: "HTPC Suite updates",
            body: `Updates are ready for ${found.join(", ")}. Install them from the HTPC Suite panel.`,
        });
    });
    return {
        name: "HTPC Suite",
        titleView: SP_JSX.jsx("div", { className: DFL.staticClasses.Title, children: "HTPC Suite" }),
        content: SP_JSX.jsx(Content, {}),
        icon: SP_JSX.jsx(FaGamepad, {}),
        onDismount() {
            removeEventListener("conflicts", onConflicts);
            removeEventListener("updates", onUpdates);
        },
    };
});

export { index as default };
//# sourceMappingURL=index.js.map
