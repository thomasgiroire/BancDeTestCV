/**
 * Wrapper TypeScript autour du binaire CLI autonome `banc-cv` (macOS) / `banc-cv.exe` (Windows).
 * À intégrer dans le projet logiciel qui exécute les scénarios Gherkin sur le banc de test.
 */

import { ChildProcessWithoutNullStreams, execFile, spawn } from "node:child_process";
import { createInterface, Interface as ReadlineInterface } from "node:readline";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

export type SlotId = 1 | 2;
export type CardAction =
  | "insert"
  | "remove"
  | "rest"
  | "tear"
  | "partial"
  | "glitch"
  | "ensure"
  | "state"
  | "reset_state"
  | "abort";
export type TheoreticalCardState = "INSERTED" | "REMOVED" | "PARTIAL" | "UNKNOWN";

export interface TimingMetrics {
  remove_normal_ms?: number | null;
  remove_fast_ms?: number | null;
  insert_ms?: number | null;
  remove_fast_jitter_ms?: number | null;
  samples?: number;
}

export interface BenchActionResult {
  id?: string;
  ok: boolean;
  action: CardAction;
  slot?: SlotId;
  reader?: string | null;
  reader_checked?: boolean;
  port?: string;
  readable?: boolean | null;
  atr?: string;
  target_angle?: number;
  used_angle?: number;
  extra_deg?: number;
  attempts?: number;
  duration_ms?: number;
  theoretical_state?: TheoreticalCardState;
  estimated_cutoff_ms?: number;
  armed?: boolean;
  delay_ms?: number;
  hold_ms?: number;
  skipped?: boolean;
  cancelled?: boolean;
  ts_ms?: number;
  error?: string;
  error_type?: string;
  calibration_required?: boolean;
  calibration_path?: string;
  calibration_command?: string;
  exit_code?: number;
}

export interface BenchSessionReadyEvent {
  ok: boolean;
  event: "ready" | "error";
  version?: string;
  port?: string;
  slot?: SlotId;
  theoretical_state?: TheoreticalCardState;
  timings?: TimingMetrics | null;
  calibration_exists?: boolean;
  calibration_required?: boolean;
  calibration_path?: string;
  error?: string;
  ts_ms?: number;
}

export interface BenchStatusResult {
  ok: boolean;
  version: string;
  reader_checked?: boolean;
  arduino: {
    connected: boolean;
    port: string | null;
    ping?: boolean;
    angle?: number;
    attached?: boolean;
    error?: string;
  };
  readers: Array<{
    name: string;
    readable: boolean;
    atr: string;
  }>;
  calibration_path: string;
  calibration_exists: boolean;
  calibration_required?: boolean;
  calibration: Record<string, unknown>;
}

export interface BenchCliOptions {
  /** Chemin ou nom du binaire (défaut: BANC_CV_BIN ou `banc-cv.exe` sous Windows / `banc-cv` sous macOS) */
  binaryPath?: string;
  /** Port série optionnel (ex: "COM3" ou "/dev/cu.usbmodem2101") */
  port?: string;
  /** Chemin optionnel vers calibration.json */
  calibrationPath?: string;
  /**
   * Mode banc de test : ne pas accéder au lecteur PC/SC (`--no-reader`).
   * Activé par défaut (`true`) car le lecteur est occupé par le logiciel testé.
   */
  noReader?: boolean;
  /** Timeout processus en ms (défaut: 15000 ms, couvre le reset DTR Arduino ~2.2s + mouvement) */
  timeoutMs?: number;
}

export class BenchCliClient {
  private readonly binary: string;
  private readonly port?: string;
  private readonly calibrationPath?: string;
  private readonly noReader: boolean;
  private readonly timeoutMs: number;

  constructor(options: BenchCliOptions = {}) {
    const defaultBin = process.platform === "win32" ? "banc-cv.exe" : "banc-cv";
    this.binary = options.binaryPath ?? process.env.BANC_CV_BIN ?? defaultBin;
    this.port = options.port ?? process.env.BANC_CV_PORT;
    this.calibrationPath = options.calibrationPath ?? process.env.BANC_CV_CALIBRATION;
    this.noReader = options.noReader ?? true;
    this.timeoutMs = options.timeoutMs ?? 15_000;
  }

  private buildCommonArgs(slot?: SlotId, extraDeg?: number): string[] {
    const args: string[] = ["--json"];
    if (this.noReader) {
      args.push("--no-reader");
    }
    if (slot !== undefined) {
      args.push("--slot", String(slot));
    }
    if (extraDeg !== undefined && extraDeg > 0) {
      args.push("--extra-deg", String(extraDeg));
    }
    if (this.port) {
      args.push("--port", this.port);
    }
    if (this.calibrationPath) {
      args.push("--calibration", this.calibrationPath);
    }
    return args;
  }

  private async runJsonCommand<T>(args: string[]): Promise<{ payload: T; exitCode: number }> {
    try {
      const { stdout } = await execFileAsync(this.binary, args, {
        timeout: this.timeoutMs,
        windowsHide: true,
      });
      return { payload: JSON.parse(stdout.trim()) as T, exitCode: 0 };
    } catch (err: unknown) {
      const execErr = err as { code?: number | string; stdout?: string; stderr?: string; message?: string };

      // Binaire introuvable dans le PATH du banc
      if (execErr.code === "ENOENT") {
        throw new Error(
          `Binaire '${this.binary}' introuvable sur le banc de test. ` +
            `Vérifiez l'installation (install.sh / install.ps1) ou définissez BANC_CV_BIN.`
        );
      }

      // En mode --json, banc-cv renvoie un JSON structuré sur stdout même en cas d'erreur (codes 1, 2, 3)
      if (execErr.stdout && execErr.stdout.trim().startsWith("{")) {
        const parsed = JSON.parse(execErr.stdout.trim()) as T;
        const numCode = typeof execErr.code === "number" ? execErr.code : 1;
        return { payload: parsed, exitCode: numCode };
      }

      throw new Error(
        `Échec d'exécution '${this.binary} ${args.join(" ")}' : ${execErr.stderr || execErr.message}`
      );
    }
  }

  async status(): Promise<BenchStatusResult> {
    const { payload } = await this.runJsonCommand<BenchStatusResult>(["status", ...this.buildCommonArgs()]);
    return payload;
  }

  async insertCard(slot: SlotId = 1, extraDeg = 0): Promise<BenchActionResult> {
    const { payload } = await this.runJsonCommand<BenchActionResult>([
      "insert",
      ...this.buildCommonArgs(slot, extraDeg),
    ]);
    if (!payload.ok) {
      throw new Error(this.formatActionError("insertion", slot, payload));
    }
    return payload;
  }

  async removeCard(slot: SlotId = 1, extraDeg = 0): Promise<BenchActionResult> {
    const { payload } = await this.runJsonCommand<BenchActionResult>([
      "remove",
      ...this.buildCommonArgs(slot, extraDeg),
    ]);
    if (!payload.ok) {
      throw new Error(this.formatActionError("retrait", slot, payload));
    }
    return payload;
  }

  async rest(slot: SlotId = 1): Promise<BenchActionResult> {
    const { payload } = await this.runJsonCommand<BenchActionResult>(["rest", ...this.buildCommonArgs(slot)]);
    return payload;
  }

  async tearCard(slot: SlotId = 1, delayMs = 0, extraDeg = 0): Promise<BenchActionResult> {
    const args = ["tear", ...this.buildCommonArgs(slot, extraDeg)];
    if (delayMs > 0) {
      args.push("--delay-ms", String(delayMs));
    }
    const { payload } = await this.runJsonCommand<BenchActionResult>(args);
    if (!payload.ok) {
      throw new Error(this.formatActionError("arrachage", slot, payload));
    }
    return payload;
  }

  async resetTheoreticalState(): Promise<BenchActionResult> {
    const args = ["reset-state", "--json"];
    if (this.port) args.push("--port", this.port);
    const { payload } = await this.runJsonCommand<BenchActionResult>(args);
    return payload;
  }

  private formatActionError(label: string, slot: SlotId, res: BenchActionResult): string {
    if (res.exit_code === 3) {
      return `[Banc non calibré - code 3] ${res.error}. Lancez 'banc-cv calibrate --slot ${slot}' sur le banc.`;
    }
    if (res.exit_code === 2) {
      return `[Erreur matérielle banc - code 2] (${res.error_type}) ${res.error}`;
    }
    return (
      `[Échec mécanique ${label} fente ${slot} - code ${res.exit_code ?? 1}] ` +
      `angle atteint=${res.used_angle}°, essais=${res.attempts}, carte lisible=${res.readable}`
    );
  }
}

/**
 * Client persistant NDJSON (`banc-cv session --machine`) :
 * Ouvre le port série Arduino UNE seule fois en `BeforeAll` (0 reset DTR entre commandes),
 * permettant des arrachages précis (< 10 ms de latence) pendant une signature SESAM-Vitale.
 */
export class BenchSessionClient {
  private readonly binary: string;
  private readonly port?: string;
  private readonly calibrationPath?: string;
  private readonly defaultSlot: SlotId;
  private proc: ChildProcessWithoutNullStreams | null = null;
  private rl: ReadlineInterface | null = null;
  private seq = 0;
  private pending = new Map<string, { resolve: (v: BenchActionResult) => void; reject: (e: Error) => void }>();
  public readyInfo: BenchSessionReadyEvent | null = null;

  constructor(options: BenchCliOptions & { defaultSlot?: SlotId } = {}) {
    const defaultBin = process.platform === "win32" ? "banc-cv.exe" : "banc-cv";
    this.binary = options.binaryPath ?? process.env.BANC_CV_BIN ?? defaultBin;
    this.port = options.port ?? process.env.BANC_CV_PORT;
    this.calibrationPath = options.calibrationPath ?? process.env.BANC_CV_CALIBRATION;
    this.defaultSlot = options.defaultSlot ?? 1;
  }

  async start(bootTimeoutMs = 10_000): Promise<BenchSessionReadyEvent> {
    if (this.proc) {
      return this.readyInfo!;
    }
    const args = ["session", "--machine", "--slot", String(this.defaultSlot)];
    if (this.port) args.push("--port", this.port);
    if (this.calibrationPath) args.push("--calibration", this.calibrationPath);

    const proc = spawn(this.binary, args, { windowsHide: true });
    this.proc = proc;
    this.rl = createInterface({ input: proc.stdout });

    return new Promise<BenchSessionReadyEvent>((resolve, reject) => {
      const timer = setTimeout(() => {
        reject(new Error(`Timeout démarrage session banc-cv (${bootTimeoutMs} ms)`));
      }, bootTimeoutMs);

      let initialized = false;
      this.rl!.on("line", (line: string) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let msg: BenchActionResult & BenchSessionReadyEvent;
        try {
          msg = JSON.parse(trimmed);
        } catch {
          return;
        }
        if (!initialized) {
          initialized = true;
          clearTimeout(timer);
          this.readyInfo = msg;
          if (!msg.ok) {
            reject(new Error(msg.error ?? "Échec initialisation session banc-cv"));
          } else {
            resolve(msg);
          }
          return;
        }
        const reqId = msg.id;
        if (reqId && this.pending.has(reqId)) {
          const handler = this.pending.get(reqId)!;
          this.pending.delete(reqId);
          handler.resolve(msg);
        }
      });

      proc.on("exit", (code) => {
        clearTimeout(timer);
        for (const [, h] of this.pending) {
          h.reject(new Error(`Session banc-cv terminée prématurément (code ${code})`));
        }
        this.pending.clear();
        this.proc = null;
        this.rl = null;
      });
    });
  }

  async send(cmd: string, params: Record<string, unknown> = {}, timeoutMs = 15_000): Promise<BenchActionResult> {
    if (!this.proc) {
      throw new Error("La session banc-cv n'est pas démarrée. Appelez start() en BeforeAll.");
    }
    const id = `req-${++this.seq}`;
    const payload = JSON.stringify({ id, cmd, ...params }) + "\n";

    return new Promise<BenchActionResult>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`Timeout commande session '${cmd}' (${timeoutMs} ms)`));
      }, timeoutMs);

      this.pending.set(id, {
        resolve: (res) => {
          clearTimeout(timer);
          if (!res.ok) {
            reject(new Error(`[banc-cv session ${cmd}] ${res.error ?? "Échec action"}`));
          } else {
            resolve(res);
          }
        },
        reject: (err) => {
          clearTimeout(timer);
          reject(err);
        },
      });

      this.proc!.stdin.write(payload);
    });
  }

  getTimings(): TimingMetrics | null {
    return this.readyInfo?.timings ?? null;
  }

  insertCard(slot: SlotId = this.defaultSlot, extraDeg = 0): Promise<BenchActionResult> {
    return this.send("insert", { slot, extra_deg: extraDeg });
  }

  removeCard(slot: SlotId = this.defaultSlot, extraDeg = 0): Promise<BenchActionResult> {
    return this.send("remove", { slot, extra_deg: extraDeg });
  }

  tearCard(slot: SlotId = this.defaultSlot, delayMs = 0, wait = true, extraDeg = 0): Promise<BenchActionResult> {
    return this.send("tear", { slot, delay_ms: delayMs, wait, extra_deg: extraDeg }, Math.max(15_000, delayMs + 5_000));
  }

  partialInsert(slot: SlotId = this.defaultSlot, offsetDeg = 3): Promise<BenchActionResult> {
    return this.send("partial", { slot, offset_deg: offsetDeg });
  }

  glitchCard(slot: SlotId = this.defaultSlot, holdMs = 250, extraDeg = 0): Promise<BenchActionResult> {
    return this.send("glitch", { slot, hold_ms: holdMs, extra_deg: extraDeg }, Math.max(15_000, holdMs + 5_000));
  }

  ensureState(state: Exclude<TheoreticalCardState, "UNKNOWN">, slot: SlotId = this.defaultSlot, force = false): Promise<BenchActionResult> {
    return this.send("ensure", { slot, state, force });
  }

  getTheoreticalState(): Promise<BenchActionResult> {
    return this.send("state");
  }

  resetTheoreticalState(): Promise<BenchActionResult> {
    return this.send("reset_state");
  }

  abort(): Promise<BenchActionResult> {
    return this.send("abort");
  }

  async close(): Promise<void> {
    if (!this.proc) return;
    try {
      await this.send("quit", {}, 3_000);
    } catch {
      this.proc?.kill();
    } finally {
      this.rl?.close();
      this.proc = null;
      this.rl = null;
    }
  }
}
