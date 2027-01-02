import assert from 'node:assert/strict';
import test from 'node:test';
import rollMod from '../../earforge/static/roll.js';

const { Roll, noteAlpha } = rollMod;

function makeMockCanvas() {
  const fills = [];
  const ctx = {
    globalAlpha: 1,
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 1,
    font: '',
    setTransform() {},
    clearRect() {},
    fillRect(x, y, w, h) {
      fills.push({ x, y, w, h, alpha: this.globalAlpha, color: this.fillStyle });
    },
    beginPath() {},
    moveTo() {},
    lineTo() {},
    stroke() {},
    fillText() {},
    drawImage() {},
  };
  return {
    fills,
    canvas: {
      width: 0,
      height: 0,
      style: {},
      getContext: () => ctx,
      addEventListener() {},
    },
    ctx,
  };
}

test('noteAlpha maps finite velocities to 0.30..0.98 and keeps legacy notes at 0.66', () => {
  assert.equal(noteAlpha(undefined), 0.66);
  assert.equal(noteAlpha(null), 0.66);
  assert.equal(noteAlpha(NaN), 0.66);
  assert.equal(noteAlpha(Infinity), 0.66);
  assert.equal(noteAlpha(-Infinity), 0.66);
  assert.equal(noteAlpha('90'), 0.66);

  assert.ok(Math.abs(noteAlpha(120) - (0.30 + (120 / 127) * 0.68)) < 1e-12);
  assert.ok(Math.abs(noteAlpha(25) - (0.30 + (25 / 127) * 0.68)) < 1e-12);
  assert.ok(noteAlpha(120) > noteAlpha(25) + 0.45);
  assert.equal(noteAlpha(0), noteAlpha(1));
  assert.equal(noteAlpha(-10), noteAlpha(1));
  assert.equal(noteAlpha(200), 0.98);
  assert.equal(noteAlpha(127), 0.98);
});

test('Roll._renderLayer shades note rectangles by velocity and resets globalAlpha', () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevDpr = globalThis.devicePixelRatio;
  const prevAdd = globalThis.addEventListener;
  const display = makeMockCanvas();
  const layer = makeMockCanvas();
  globalThis.document = { createElement: () => layer.canvas };
  globalThis.window = globalThis;
  globalThis.devicePixelRatio = 1;
  globalThis.addEventListener = () => {};
  try {
    const roll = new Roll(display.canvas, { clientWidth: 800, scrollLeft: 0 });
    roll.setData(
      ['electric_bass'],
      [
        { instrument: 'electric_bass', pitch: 40, start_time: 0.1, end_time: 0.5, velocity: 25 },
        { instrument: 'electric_bass', pitch: 45, start_time: 0.6, end_time: 1.0, velocity: 120 },
        { instrument: 'electric_bass', pitch: 50, start_time: 1.1, end_time: 1.5 },
      ],
      4,
      null,
    );
    const noteFills = layer.fills.filter((f) => f.color === rollMod.colorFor(0));
    assert.equal(noteFills.length, 3);
    assert.ok(Math.abs(noteFills[0].alpha - noteAlpha(25)) < 1e-9);
    assert.ok(Math.abs(noteFills[1].alpha - noteAlpha(120)) < 1e-9);
    assert.equal(noteFills[2].alpha, 0.66);
    assert.equal(layer.ctx.globalAlpha, 1);
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.devicePixelRatio = prevDpr;
    globalThis.addEventListener = prevAdd;
  }
});

test('Roll caches theme colors across draw() calls and updates on refreshTheme()', () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevDpr = globalThis.devicePixelRatio;
  const prevAdd = globalThis.addEventListener;
  const prevGetCS = globalThis.getComputedStyle;
  const display = makeMockCanvas();
  const layer = makeMockCanvas();
  let calls = 0;
  let playhead = '#f4f4f6';
  globalThis.document = { documentElement: {}, createElement: () => layer.canvas };
  globalThis.window = globalThis;
  globalThis.devicePixelRatio = 1;
  globalThis.addEventListener = () => {};
  globalThis.getComputedStyle = () => {
    calls++;
    return { getPropertyValue: (k) => (k === '--roll-playhead' ? playhead : '') };
  };
  try {
    const roll = new Roll(display.canvas, { clientWidth: 800, scrollLeft: 0 });
    roll.setData(['bass'], [], 4, null);
    assert.equal(calls, 1);
    roll.draw();
    roll.draw();
    assert.equal(calls, 1);
    playhead = '#111113';
    roll.refreshTheme();
    assert.equal(calls, 2);
    assert.equal(roll._theme.playhead, '#111113');
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.devicePixelRatio = prevDpr;
    globalThis.addEventListener = prevAdd;
    globalThis.getComputedStyle = prevGetCS;
  }
});
