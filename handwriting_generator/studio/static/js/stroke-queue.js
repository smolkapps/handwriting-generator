// Sends written words to the server one after another, so nobody waits for the network
// between words. Unsent words stay on this device until the server has them.

import { api, isAbort } from "./api.js";
import { device } from "./session.js";

const BATCH = 8;
const RETRY_MS = [3000, 8000, 20000, 45000];
const queues = new Map();

/** The queue for a handwriting outlives the screen, so leaving doesn't interrupt saving. */
export function strokeQueue(handId) {
  const key = device.key(`unsent:${handId}`);
  if (!queues.has(key)) queues.set(key, new StrokeQueue(handId));
  return queues.get(key);
}

export function forgetQueues() {
  queues.forEach((queue) => clearTimeout(queue.timer));
  queues.clear();
}

class StrokeQueue extends EventTarget {
  constructor(handId) {
    super();
    this.handId = handId;
    this.store = `unsent:${handId}`;
    this.items = device.get(this.store, []);
    this.error = null;
    this.source = null; // where the server keeps this session's words together
    this.attempt = 0;
    addEventListener("online", () => this.error?.temporary && this.retry());
  }

  add(item) {
    this.items.push(item);
    this.persist();
    this.pump();
  }

  retry() {
    clearTimeout(this.timer);
    this.error = null;
    this.pump();
  }

  discard() {
    clearTimeout(this.timer);
    this.items = [];
    this.error = null;
    this.persist();
    this.changed();
  }

  /** Set once saving needs attention. A busy server is waited for without a fuss. */
  get trouble() {
    const waiting = this.error?.retryAfter && this.error.retryAfter < 30 && this.attempt < 4;
    return waiting ? null : this.error;
  }

  /** True once nothing is waiting; false if saving stopped with words still here. */
  async settled() {
    while (this.items.length && !this.trouble) {
      await new Promise((resolve) => { this.addEventListener("change", resolve, { once: true }); });
    }
    return !this.items.length;
  }

  persist() {
    if (this.items.length) this.kept = device.set(this.store, this.items);
    else device.remove(this.store);
  }

  changed() {
    this.dispatchEvent(new Event("change"));
  }

  async pump() {
    this.changed();
    if (this.busy || this.error) return;
    this.busy = true;
    let most = BATCH;
    while (this.items.length && !this.error) {
      const batch = this.nextBatch(most);
      try {
        const result = await api.learnStrokes(this.handId, batch, this.source);
        this.source = result.added[0]?.source ?? this.source;
        for (const item of batch) {
          this.done(item, {
            hand: result.hand,
            added: result.added.filter((w) => w.text === item.text),
            skipped: result.skipped.filter((w) => w.text === item.text),
          });
        }
      } catch (error) {
        if (isAbort(error)) break;
        if (error.code !== "invalid") this.fail(error);
        else if (batch.length > 1) most = 1; // find the one word that isn't accepted
        else this.done(batch[0], { added: [], skipped: [{ text: batch[0].text, reason: error.message }] });
      }
    }
    this.busy = false;
    this.changed();
  }

  /** Words written while the last one was being saved go together. Results are matched by their text. */
  nextBatch(most) {
    const seen = new Set();
    return this.items.slice(0, most).filter((item) => !seen.has(item.text) && seen.add(item.text));
  }

  done(item, result) {
    this.attempt = 0;
    this.items = this.items.filter((other) => other !== item);
    this.persist();
    this.dispatchEvent(new CustomEvent("saved", { detail: { item, result } }));
    this.changed();
  }

  fail(error) {
    this.error = error;
    if (!error.temporary) return;
    const wait = error.retryAfter * 1000 || RETRY_MS[Math.min(this.attempt, RETRY_MS.length - 1)];
    this.attempt += 1;
    this.timer = setTimeout(() => this.retry(), wait);
  }
}
