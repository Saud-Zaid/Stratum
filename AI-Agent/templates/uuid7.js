/**
 * A UUID version 7 (RFC 9562 section 5.7) for the `id` of a new note.
 * 48-bit Unix time in milliseconds, version 7, a 12-bit counter in rand_a (RFC 9562 section 6.2, method 1) so that
 * two ids made in the same millisecond still sort in creation order, variant 10, and 62 random bits in rand_b.
 * Called from a template as <% tp.user.uuid7() %>.
 * @returns {string} a lowercase UUIDv7 such as 019b2a3c-4d5e-7f00-8a1b-2c3d4e5f6071
 */
let lastMs = -1;
let counter = 0;

function format(ms, seq, rand) {
  const b = new Uint8Array(16);
  b[0] = Math.floor(ms / 2 ** 40) & 0xff;
  b[1] = Math.floor(ms / 2 ** 32) & 0xff;
  b[2] = (ms >>> 24) & 0xff;
  b[3] = (ms >>> 16) & 0xff;
  b[4] = (ms >>> 8) & 0xff;
  b[5] = ms & 0xff;
  b[6] = 0x70 | ((seq >>> 8) & 0x0f);
  b[7] = seq & 0xff;
  b[8] = 0x80 | (rand[0] & 0x3f);
  for (let i = 9; i < 16; i++) b[i] = rand[i - 8];
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

function uuid7(now) {
  let ms = typeof now === "number" ? now : Date.now();
  const rand = new Uint8Array(10);
  crypto.getRandomValues(rand);
  if (ms > lastMs) {
    lastMs = ms;
    counter = ((rand[8] << 8) | rand[9]) & 0x07ff; // a random start in the lower half leaves room to count up
  } else {
    counter += 1; // same millisecond, or the clock went back: keep the last time and count up
    if (counter > 0x0fff) {
      lastMs += 1; // counter rollover: borrow the next millisecond (RFC 9562 section 6.2)
      counter = 0;
    }
    ms = lastMs;
  }
  return format(ms, counter, rand);
}

module.exports = uuid7;
