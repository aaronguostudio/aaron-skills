import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

// Minimal GIF reader: enough to enforce the README demo budget without a parser dependency.
export function parseGif(buffer) {
  const signature = buffer.subarray(0, 6).toString('latin1');
  if (signature !== 'GIF89a' && signature !== 'GIF87a') throw new Error('R5 README GIF: not a GIF file');
  const width = buffer.readUInt16LE(6);
  const height = buffer.readUInt16LE(8);
  // Count distinct palette entries, not table slots: encoders pad tables to a power of two.
  const colours = new Set();
  const readTable = (start, packed) => {
    const size = 2 ** ((packed & 0x07) + 1);
    for (let i = start; i < start + 3 * size; i += 3) colours.add(buffer.readUIntBE(i, 3));
    return start + 3 * size;
  };
  let offset = buffer[10] & 0x80 ? readTable(13, buffer[10]) : 13;
  let frames = 0;
  let totalDelay = 0; // hundredths of a second
  while (offset < buffer.length) {
    const block = buffer[offset];
    if (block === 0x3b) break; // trailer
    if (block === 0x21) { // extension
      if (buffer[offset + 1] === 0xf9) { totalDelay += buffer.readUInt16LE(offset + 4); offset += 8; }
      else { offset += 2; while (buffer[offset] !== 0) offset += 1 + buffer[offset]; offset += 1; }
    } else if (block === 0x2c) { // image descriptor
      frames++;
      offset += 10;
      if (buffer[offset - 1] & 0x80) offset = readTable(offset, buffer[offset - 1]);
      offset += 1; // LZW minimum code size
      while (buffer[offset] !== 0) offset += 1 + buffer[offset];
      offset += 1;
    } else throw new Error(`R5 README GIF: unexpected block 0x${block.toString(16)} at byte ${offset}`);
  }
  return { width, height, colours: colours.size, frames, totalDelay, fps: frames / (totalDelay / 100) };
}

export function assertBudget(stats, bytes) {
  assert.ok(stats.width <= 900, `R5 README GIF: ${stats.width}px wide exceeds the 900px budget; re-export the GIF at <= 900px`);
  assert.ok(stats.colours <= 128, `R5 README GIF: ${stats.colours} distinct palette colours exceed the 128-colour budget; re-quantize the GIF to <= 128 colours`);
  assert.ok(stats.fps <= 12, `R5 README GIF: ${stats.fps.toFixed(2)} fps exceeds the 12 fps budget; re-export at <= 12 fps`);
  assert.ok(bytes.length <= 1024 * 1024, `R5 README GIF: ${bytes.length} bytes exceeds the 1 MiB budget; re-compress the GIF`);
}

test('README demo GIF stays within the published budget', async () => {
  const bytes = await readFile(new URL('../public/media/walkthrough-demo.gif', import.meta.url));
  assertBudget(parseGif(bytes), bytes);
});
