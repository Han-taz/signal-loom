import { z } from "zod";

import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { compactDecimal } from "@/lib/format";
import { endedOrderReason, isUnresolvedOrderStatus } from "@/lib/order-status";
import { describeFailure } from "@/lib/plain-error";
import {
  OrderIntentRequestSchema,
  type OrderIntentRequest,
  type OrderRecord,
} from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";

/** An order as the user means it. The desk owns the key that makes it one logical order. */
export type OrderRequest = Omit<OrderIntentRequest, "run_id">;

export type SubmitOutcome =
  /** The broker has it. */
  | { kind: "accepted"; order: OrderRecord }
  /** Risk checks or the broker said no. Nothing is at the broker. */
  | { kind: "rejected"; reasons: string[] }
  /** A repeat of an order that was cancelled, maybe after a partial fill. Nothing new was sent. */
  | { kind: "ended"; order: OrderRecord; reasons: string[] }
  /** Nobody knows. The key is kept, so sending the same order again cannot buy twice. */
  | { kind: "unresolved"; attempt: PendingAttempt }
  /** Never processed as an order: blocked here, or refused as a request. */
  | { kind: "refused"; code: string; message: string };

const PendingAttemptSchema = z.object({
  signature: z.string(),
  intent: OrderIntentRequestSchema,
  sentAt: z.number(),
  state: z.enum(["sending", "unresolved"]),
  message: z.string(),
});
export type PendingAttempt = z.infer<typeof PendingAttemptSchema>;

export interface AttemptStore {
  load(): PendingAttempt[];
  save(attempts: readonly PendingAttempt[]): void;
}

const STORAGE_KEY = "signalloom.orders.unresolved";

/** Unresolved keys outlive a reload, or the next click would mint a new key and buy twice. */
export const browserAttemptStore: AttemptStore = {
  load() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      return raw ? (z.array(PendingAttemptSchema).safeParse(JSON.parse(raw)).data ?? []) : [];
    } catch {
      return [];
    }
  },
  save(attempts) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(attempts));
    } catch {
      // Without storage the keys still hold for the life of this page.
    }
  },
};

/** Two requests with one signature are the same logical order. */
export function orderSignature(order: OrderRequest): string {
  return [
    order.strategy_id,
    symbolKey(order.symbol),
    order.side,
    compactDecimal(order.quantity).replace(/^0+(?=\d)/, ""),
    order.spec.kind,
    order.spec.kind === "limit" ? compactDecimal(order.spec.limit_price).replace(/^0+(?=\d)/, "") : "",
  ].join("|");
}

function newRunId(): string {
  // crypto.randomUUID is missing on plain http, which is how a phone on the home network connects.
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  return `ui-${Date.now().toString(36)}-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

/** True when the server or broker may have acted even though no usable answer arrived. */
function outcomeUnknown(error: unknown): boolean {
  if (!(error instanceof ApiRequestError)) return true;
  const { status } = error;
  return status < 400 || status === 408 || status === 409 || status === 499 || status >= 500;
}

interface OrderDeskOptions {
  client: Pick<SignalLoomApiClient, "submitOrderIntent">;
  store?: AttemptStore;
  /** Read at the moment of sending, so a halt that landed a second ago counts. */
  blockedReason: () => string | null;
}

/**
 * The only path from this UI to `POST /orders/intents`.
 *
 * One key per logical order. It is kept while the outcome is unknown and replaced after a
 * confirmed success, a rejection, or a change to the order.
 */
export class OrderDesk {
  private attempts: readonly PendingAttempt[] = [];
  private readonly inFlight = new Map<string, Promise<SubmitOutcome>>();
  private readonly listeners = new Set<() => void>();

  constructor(private readonly options: OrderDeskOptions) {}

  /** Reads stored attempts. Separate from the constructor so server rendering stays empty. */
  restore(): void {
    const stored = this.options.store?.load() ?? [];
    const known = new Set(this.attempts.map(({ signature }) => signature));
    // Still "sending" in storage means the page closed before the answer came.
    const orphaned = stored
      .filter(({ signature }) => !known.has(signature))
      .map((attempt): PendingAttempt => ({ ...attempt, state: "unresolved" }));
    this.setAttempts([...this.attempts, ...orphaned]);
  }

  getAttempts = (): readonly PendingAttempt[] => this.attempts;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  submit(order: OrderRequest): Promise<SubmitOutcome> {
    const signature = orderSignature(order);
    const open = this.attempts.find((attempt) => attempt.signature === signature);
    // The server hashes the reference price into its key, so a repeat must send the old one.
    return this.run(signature, open?.intent ?? { ...order, run_id: newRunId() });
  }

  /** Sends the stored order again, byte for byte. The server answers with the first result. */
  retry(attempt: PendingAttempt): Promise<SubmitOutcome> {
    return this.run(attempt.signature, attempt.intent);
  }

  /** Clears attempts whose fate the server's order list now shows. Returns the ones it settled. */
  settleFrom(orders: readonly OrderRecord[]): OrderRecord[] {
    const settled = this.attempts.flatMap((attempt) => {
      if (this.inFlight.has(attempt.signature)) return [];
      const match = orders.find(({ run_id }) => run_id === attempt.intent.run_id);
      return match && !isUnresolvedOrderStatus(match.status) ? [match] : [];
    });
    if (settled.length > 0) {
      const runIds = new Set(settled.map(({ run_id }) => run_id));
      this.setAttempts(this.attempts.filter(({ intent }) => !runIds.has(intent.run_id)));
    }
    return settled;
  }

  dismiss(attempt: PendingAttempt): void {
    this.drop(attempt.signature);
  }

  private run(signature: string, intent: OrderIntentRequest): Promise<SubmitOutcome> {
    const running = this.inFlight.get(signature);
    if (running) return running;
    const sending = this.send(signature, intent).finally(() => this.inFlight.delete(signature));
    this.inFlight.set(signature, sending);
    return sending;
  }

  private async send(signature: string, intent: OrderIntentRequest): Promise<SubmitOutcome> {
    const blocked = this.options.blockedReason();
    if (blocked) return { kind: "refused", code: "blocked", message: blocked };
    const parsed = OrderIntentRequestSchema.safeParse(intent);
    if (!parsed.success) {
      return { kind: "refused", code: "invalid_order", message: describeFailure(new ApiRequestError(422, "invalid_order", "")) };
    }
    const attempt: PendingAttempt = {
      signature, intent: parsed.data, sentAt: Date.now(), state: "sending", message: "",
    };
    this.keep(attempt);

    try {
      const record = await this.options.client.submitOrderIntent(attempt.intent);
      if (isUnresolvedOrderStatus(record.status)) return this.unresolved(attempt, record.status);
      this.drop(signature);
      // Replaying the key of a finished order returns the stored record with a success status code.
      const reason = endedOrderReason(record);
      if (reason === null) return { kind: "accepted", order: record };
      return record.status === "rejected" ? { kind: "rejected", reasons: [reason] } : { kind: "ended", order: record, reasons: [reason] };
    } catch (error) {
      if (outcomeUnknown(error)) return this.unresolved(attempt, describeFailure(error));
      this.drop(signature);
      if (error instanceof ApiRequestError && (error.code === "risk_rejected" || error.code === "kill_switch_active")) {
        const detail = error.code === "kill_switch_active" ? "kill_switch_active" : (error.detail ?? error.message);
        return { kind: "rejected", reasons: typeof detail === "string" ? [detail] : detail };
      }
      return {
        kind: "refused",
        code: error instanceof ApiRequestError ? error.code : "failed",
        message: describeFailure(error),
      };
    }
  }

  private unresolved(attempt: PendingAttempt, message: string): SubmitOutcome {
    const kept: PendingAttempt = { ...attempt, state: "unresolved", message };
    this.keep(kept);
    return { kind: "unresolved", attempt: kept };
  }

  private keep(attempt: PendingAttempt): void {
    this.setAttempts([...this.attempts.filter(({ signature }) => signature !== attempt.signature), attempt]);
  }

  private drop(signature: string): void {
    this.setAttempts(this.attempts.filter((attempt) => attempt.signature !== signature));
  }

  private setAttempts(next: readonly PendingAttempt[]): void {
    this.attempts = next;
    this.options.store?.save(next);
    for (const listener of this.listeners) listener();
  }
}
