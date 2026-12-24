// Writes held back for a moment, so a run of arrow keys on a slider sends its
// last value alone. Writes go out one after another, in the order they were put.

export const WRITE_WAIT = 400;

export class PendingWrites {
  constructor(wait = WRITE_WAIT) {
    this.wait = wait;
    this.held = new Map();
    this.sent = Promise.resolve();
  }

  // `send` replaces a held write under the same key and starts its wait again.

  put(key, send) {
    clearTimeout(this.held.get(key)?.timer);
    this.held.set(key, { send, timer: setTimeout(() => this.release(key), this.wait) });
  }

  release(key) {
    const { send, timer } = this.held.get(key);
    clearTimeout(timer);
    this.held.delete(key);
    this.sent = this.sent.then(send).catch(() => {});
  }

  // Send every held write now, and wait until all of them are done.

  async flush() {
    for (const key of [...this.held.keys()]) this.release(key);
    await this.sent;
  }
}
