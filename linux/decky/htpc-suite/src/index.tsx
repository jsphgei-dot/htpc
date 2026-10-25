// HTPC Suite panel in Steam's quick access menu: save sync for the logged in Steam account, the game streaming cache
// and suite updates, all driven by the suite's own commands through the backend in main.py
import { ButtonItem, Field, PanelSection, PanelSectionRow, staticClasses } from "@decky/ui";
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
type Status = {
  installed: boolean;
  saves: Saves | null;
  stream: { games: Game[] } | null;
  updates: { found: string[] } | null;
};
type Report = { pushed?: string[]; pulled?: string[]; conflicts?: string[]; errors?: string[]; offline?: boolean };

const getStatus = callable<[], Status>("status");
const syncNow = callable<[], Report>("sync_now");
const resolve = callable<[key: string, keep: string], boolean>("resolve");
const resolveAll = callable<[keep: string], boolean>("resolve_all");
const updateNow = callable<[], string>("update_now");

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

function summary(r: Report) {
  if (r.offline) return "The shared folder is out of reach, so it will try again later";
  if (r.errors && r.errors.length) return r.errors[r.errors.length - 1];
  const parts = [];
  if (r.pulled && r.pulled.length) parts.push(`${r.pulled.length} brought in`);
  if (r.pushed && r.pushed.length) parts.push(`${r.pushed.length} sent`);
  if (r.conflicts && r.conflicts.length) parts.push(`${r.conflicts.length} to choose`);
  return parts.length ? `Saves: ${parts.join(", ")}` : "Saves are up to date";
}

function SavesSection({ saves, busy, run }: { saves: Saves | null; busy: string; run: (what: string, fn: () => Promise<void>) => void }) {
  if (!saves || !saves.on) {
    return (
      <PanelSection title="Saves">
        <PanelSectionRow>
          <Field label="Save sync is off" description="Switch it on in HTPC Suite on the desktop" />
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
            <Field label={saveName(key)} description={`This machine: ${when(c.here_time)}. Shared: ${when(c.shared_time)}`} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={!!busy} onClick={() => run(key, async () => { await resolve(key, "here"); })}>
              Keep this machine's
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
              Keep all from this machine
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

function CacheSection({ stream }: { stream: Status["stream"] }) {
  if (!stream) return null;
  return (
    <PanelSection title="Game cache">
      {stream.games.length === 0 && (
        <PanelSectionRow>
          <Field label="No game in play" description="A game copies to this machine once you play it" />
        </PanelSectionRow>
      )}
      {stream.games.map((g) => (
        <PanelSectionRow key={`${g.system}/${g.game}`}>
          <Field label={g.game} description={!g.copying ? "Plays from the network (not enough room to copy)" :
            g.percent >= 100 ? "Plays from this machine" : `Copying, ${g.percent}% done`} />
        </PanelSectionRow>
      ))}
    </PanelSection>
  );
}

function UpdatesSection({ updates, busy, run }: { updates: Status["updates"]; busy: string; run: (what: string, fn: () => Promise<void>) => void }) {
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
          <Field label="Loading" />
        </PanelSectionRow>
      </PanelSection>
    );
  }
  if (!status.installed) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label="HTPC Suite is not installed" description="Run linux/install.sh from the htpc repo" />
        </PanelSectionRow>
      </PanelSection>
    );
  }
  return (
    <>
      <SavesSection saves={status.saves} busy={busy} run={run} />
      <CacheSection stream={status.stream} />
      <UpdatesSection updates={status.updates} busy={busy} run={run} />
    </>
  );
}

export default definePlugin(() => {
  const onConflicts = addEventListener<[keys: string[]]>("conflicts", (keys) => {
    toaster.toast({
      title: "Save conflict",
      body: `Two machines changed ${keys.map(saveName).join(", ")}. Pick one in the HTPC Suite panel.`,
    });
  });
  const onUpdates = addEventListener<[found: string[]]>("updates", (found) => {
    toaster.toast({ title: "HTPC Suite updates", body: `${found.join(", ")}. Update from the HTPC Suite panel.` });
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
