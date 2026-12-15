// HTPC Suite panel in Steam's quick access menu: save sync for the logged in Steam account, the game streaming cache, the phone bottom screen
// and suite updates, all driven by the suite's own commands through the backend in main.py
import { ButtonItem, ConfirmModal, Field, PanelSection, PanelSectionRow, showModal, staticClasses, ToggleField } from "@decky/ui";
import { addEventListener, callable, definePlugin, removeEventListener, toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { FaGamepad } from "react-icons/fa";

type Conflict = { here_time: number; shared_time: number };
type Saves = {
  on: boolean;
  account_name: string;
  pending: boolean;
  last_sync: number | null;
  conflicts: Record<string, Conflict>;
};
type Game = { game: string; system: string; percent: number; copying: boolean; open: boolean };
type Kept = { game: string; system: string; size: number; last: number; chosen?: boolean };
type Phone = { on: boolean; sharing: boolean; virtual: boolean; both: boolean; game: string; choice: string };
type Status = {
  installed: boolean;
  saves: Saves | null;
  stream: { games: Game[]; kept: Kept[]; limit: number } | null;
  updates: { found: string[] } | null;
  phone: Phone | null;
};
type Run = (what: string, fn: () => Promise<void>) => void;
type Report = { pushed?: string[]; pulled?: string[]; conflicts?: string[]; errors?: string[]; offline?: boolean };

const getStatus = callable<[], Status>("status");
const syncNow = callable<[], Report>("sync_now");
const resolve = callable<[key: string, keep: string], boolean>("resolve");
const resolveAll = callable<[keep: string], boolean>("resolve_all");
const updateNow = callable<[], string>("update_now");
const clearCache = callable<[], boolean>("clear_cache");
const setPhone = callable<[on: boolean], boolean>("set_phone");
const setBoth = callable<[on: boolean], boolean>("set_both");
const setGameScreens = callable<[choice: string], boolean>("set_game_screens");

// melonds/Pokemon Black 2.sav reads as Pokemon Black 2.sav (melonds)
function saveName(key: string) {
  const parts = key.split("/");
  return `${parts[parts.length - 1]} (${parts[0]})`;
}

function when(seconds: number) {
  return new Date(seconds * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function ago(seconds: number | null) {
  if (!seconds) return "Not yet";
  const minutes = Math.round((Date.now() / 1000 - seconds) / 60);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  return when(seconds);
}

function gb(bytes: number) {
  return `${(bytes / 2 ** 30).toFixed(1)} GB`;
}

function summary(r: Report) {
  if (r.offline) return "Can't reach the shared folder. Saves sync when it's back.";
  if (r.errors && r.errors.length) return r.errors[r.errors.length - 1];
  const parts = [];
  if (r.pulled && r.pulled.length) parts.push(`${r.pulled.length} received`);
  if (r.pushed && r.pushed.length) parts.push(`${r.pushed.length} sent`);
  if (r.conflicts && r.conflicts.length) parts.push(`${r.conflicts.length} to resolve`);
  return parts.length ? `Saves: ${parts.join(", ")}` : "Saves are up to date";
}

function SavesSection({ saves, busy, run }: { saves: Saves | null; busy: string; run: Run }) {
  if (!saves || !saves.on) {
    return (
      <PanelSection title="Saves">
        <PanelSectionRow>
          <Field label="Save sync is off" description="Turn it on in HTPC Suite on the desktop" />
        </PanelSectionRow>
      </PanelSection>
    );
  }
  const conflicts = Object.entries(saves.conflicts || {});
  return (
    <PanelSection title="Saves">
      <PanelSectionRow>
        <Field label="Steam account" description={saves.account_name || "Not known yet"} />
      </PanelSectionRow>
      <PanelSectionRow>
        <Field label="Last sync" description={saves.pending ? `${ago(saves.last_sync)}, waiting for the shared folder` : ago(saves.last_sync)} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" disabled={!!busy} onClick={() => run("sync", async () => {
          toaster.toast({ title: "HTPC Suite", body: summary(await syncNow()) });
        })}>
          {busy === "sync" ? "Syncing..." : "Sync now"}
        </ButtonItem>
      </PanelSectionRow>
      {conflicts.map(([key, c]) => (
        <div key={key}>
          <PanelSectionRow>
            <Field label={saveName(key)} description={`This PC: ${when(c.here_time)}. Shared: ${when(c.shared_time)}`} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => run(key, async () => { await resolve(key, "here"); })}>
              Keep this PC's
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => run(key, async () => { await resolve(key, "shared"); })}>
              Use the shared copy
            </ButtonItem>
          </PanelSectionRow>
        </div>
      ))}
      {conflicts.length > 1 && (
        <>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => run("all", async () => { await resolveAll("here"); })}>
              Keep all from this PC
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => run("all", async () => { await resolveAll("shared"); })}>
              Use all shared copies
            </ButtonItem>
          </PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
}

function CacheSection({ stream, busy, run }: { stream: Status["stream"]; busy: string; run: Run }) {
  if (!stream) return null;
  const kept = stream.kept || [];
  const used = kept.reduce((sum, k) => sum + k.size, 0);
  return (
    <PanelSection title="Game cache">
      {stream.games.length === 0 && (
        <PanelSectionRow>
          <Field label="No game running" description="A game is copied to this PC when you play it" />
        </PanelSectionRow>
      )}
      {stream.games.map((g) => (
        <PanelSectionRow key={`${g.system}/${g.game}`}>
          <Field label={g.game} description={!g.copying ? "Playing from the network (not enough space to copy it)" :
            g.percent >= 100 ? "Playing from this PC" : `Copying, ${g.percent}% done`} />
        </PanelSectionRow>
      ))}
      {kept.length > 0 && (
        <PanelSectionRow>
          <Field label="Kept on this PC"
            description={`${gb(used)} of ${gb(stream.limit)} used. Games you chose stay. Of the rest, the oldest go first when a new game needs space.`} />
        </PanelSectionRow>
      )}
      {kept.map((k) => (
        <PanelSectionRow key={`kept/${k.system}/${k.game}`}>
          <Field label={k.game} description={`${k.chosen ? "Chosen to keep. " : ""}${gb(k.size)}. Last played: ${ago(k.last)}`} />
        </PanelSectionRow>
      ))}
      {kept.length > 0 && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={!!busy} onClick={() => showModal(
            <ConfirmModal strTitle="Clear the game cache?"
              strDescription="This deletes every game copy kept on this PC, including games you chose to keep. Games that are open keep their copies."
              strOKButtonText="Clear cache" onOK={() => run("clear", async () => { await clearCache(); })} />,
          )}>
            Clear cache
          </ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

function PhoneSection({ phone, busy, run }: { phone: Phone | null; busy: string; run: Run }) {
  if (!phone) return null;
  const where = phone.virtual ? "on a virtual screen" : "on the laptop panel";
  return (
    <PanelSection title="Phone bottom screen">
      <PanelSectionRow>
        <ToggleField label="Use the phone" checked={phone.on} disabled={!!busy}
          description={!phone.on ? "Games use their normal layouts" : phone.sharing ? `Sharing the bottom screen ${where}` : "Starts with the next DS, 3DS or Wii U game"}
          onChange={(on) => run("phone", async () => { await setPhone(on); })} />
      </PanelSectionRow>
      {phone.on && (
        <PanelSectionRow>
          <ToggleField label="Show both screens" checked={phone.both} disabled={!!busy}
            description={phone.both ? "DS and 3DS games show both screens on the phone, held upright" : "DS and 3DS games show the bottom screen on the phone, held sideways"}
            onChange={(on) => run("both", async () => { await setBoth(on); })} />
        </PanelSectionRow>
      )}
      {phone.on && phone.game && (
        <PanelSectionRow>
          <ToggleField label="Both screens for this game" checked={phone.choice ? phone.choice === "both" : phone.both} disabled={!!busy}
            description={`${phone.game}: ${phone.choice ? "its own choice" : "follows Show both screens"}. Applies the next time it starts`}
            onChange={(on) => run("game", async () => { await setGameScreens(on === phone.both ? "default" : on ? "both" : "bottom"); })} />
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

function UpdatesSection({ updates, busy, run }: { updates: Status["updates"]; busy: string; run: Run }) {
  const found = (updates && updates.found) || [];
  return (
    <PanelSection title="Updates">
      <PanelSectionRow>
        <Field label={found.length ? "Updates ready" : "Up to date"} description={found.length ? found.join(", ") : "HTPC Suite checks every few hours"} />
      </PanelSectionRow>
      {found.length > 0 && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={!!busy} onClick={() => run("update", async () => {
            toaster.toast({ title: "HTPC Suite", body: await updateNow() });
          })}>
            {busy === "update" ? "Updating..." : "Update now"}
          </ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

function Content() {
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState("");

  const refresh = async () => setStatus(await getStatus());
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, []);

  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
    } finally {
      setBusy("");
      refresh();
    }
  };

  if (!status) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label="Loading..." />
        </PanelSectionRow>
      </PanelSection>
    );
  }
  if (!status.installed) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label="HTPC Suite isn't installed" description="Run linux/install.sh from the htpc repo" />
        </PanelSectionRow>
      </PanelSection>
    );
  }
  return (
    <>
      <SavesSection saves={status.saves} busy={busy} run={run} />
      <CacheSection stream={status.stream} busy={busy} run={run} />
      <PhoneSection phone={status.phone} busy={busy} run={run} />
      <UpdatesSection updates={status.updates} busy={busy} run={run} />
    </>
  );
}

export default definePlugin(() => {
  const onConflicts = addEventListener<[keys: string[]]>("conflicts", (keys) => {
    toaster.toast({
      title: "Save conflict",
      body: `Two PCs changed ${keys.map(saveName).join(", ")}. Choose which to keep in the HTPC Suite panel.`,
    });
  });
  const onUpdates = addEventListener<[found: string[]]>("updates", (found) => {
    toaster.toast({
      title: "HTPC Suite updates",
      body: `Updates are ready for ${found.join(", ")}. Install them from the HTPC Suite panel.`,
    });
  });
  return {
    name: "HTPC Suite",
    titleView: <div className={staticClasses.Title}>HTPC Suite</div>,
    content: <Content />,
    icon: <FaGamepad />,
    onDismount() {
      removeEventListener("conflicts", onConflicts);
      removeEventListener("updates", onUpdates);
    },
  };
});
