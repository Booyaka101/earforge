import assert from 'node:assert/strict';
import test from 'node:test';
import {appHarness, reply} from './app-harness.mjs';

const detected = {bpm:100, beats_per_bar:4, first_downbeat:0, onset_delay:0, steady:true};
const job = {id:'saved', status:'complete', note_count:0, duration_s:12, instruments_found:[],
  export_revision:0, manual_grid:{}, resolved_grid:detected};

async function workspace() {
  const pending = {grid:[], sheets:[], metadata:[], uploads:[], deferUploads:false};
  const h = await appHarness((url, options) => {
    if (url === '/api/jobs' && !pending.deferUploads) return Promise.resolve(reply({id:'saved'}));
    if (url === '/api/library') return Promise.resolve(reply({jobs:[{...job, source_name:'saved.wav', model:'medium', created_at:'today'}]}));
    const key = url === '/api/jobs' ? 'uploads' : url.endsWith('/export/sheets') ? 'sheets'
      : url.endsWith('/grid') ? 'grid' : url === '/api/jobs/saved' ? 'metadata' : null;
    if (key) return new Promise(resolve => pending[key].push({resolve, options}));
  }, {musescore:true});
  h.state.file = new Blob(['audio']);
  h.element('goBtn').onclick();
  await h.flush();
  h.emit({type:'job_start', duration_s:12});
  h.emit({type:'job_complete', instruments:[], ...job});
  return {h, pending};
}

test('new upload clears the previous job, buffers and playhead immediately', async () => {
  const {h, pending} = await workspace();
  h.player.pos = 8;
  h.player.buffers = {original:{old:true}};
  pending.deferUploads = true;
  h.element('goBtn').onclick();
  assert.equal(h.state.jobId, null);
  assert.equal(h.player.position(), 0);
  assert.equal(Object.keys(h.player.buffers).length, 0);
});

test('sheet completion cannot download or re-enable exports during a grid save', async () => {
  const {h, pending} = await workspace();
  h.element('expSheets').click();
  h.element('gridForm').onsubmit({preventDefault(){}});
  pending.sheets[0].resolve(reply({}));
  await h.flush();
  assert.equal(h.downloads, 0);
  assert.equal(h.element('expSheets').disabled, true);
  pending.grid[0].resolve(reply({...job, export_revision:1}));
  await h.flush();
  assert.equal(h.element('expSheets').disabled, false);
});

test('a late sheet result cannot affect a new workspace', async () => {
  const {h, pending} = await workspace();
  h.element('expSheets').click();
  pending.deferUploads = true;
  h.element('goBtn').onclick();
  pending.sheets[0].resolve(reply({}));
  await h.flush();
  assert.equal(h.downloads, 0);
  assert.equal(h.element('expSheets').disabled, true);
});

test('reload saved grid resolves a conflict without resetting playback', async () => {
  const {h, pending} = await workspace();
  const original = {}, stems = {}, notes = h.state.notes;
  h.state.originalBuffer = original;
  h.state.stems = stems;
  h.player.pos = 3.25;
  const buffers = h.bufferChanges, entries = h.workspaceEntries;
  h.element('gridReload').click();
  assert.equal(pending.metadata.length, 1);
  assert.equal(h.element('gridSave').disabled, true);
  pending.metadata[0].resolve(reply({...job, export_revision:2, manual_grid:{bpm:130}, resolved_grid:{...detected,bpm:130}}));
  await h.flush();
  assert.equal(h.state.exportRevision, 2);
  assert.equal(h.element('gridBpm').value, 130);
  assert.equal(h.state.originalBuffer, original);
  assert.equal(h.state.stems, stems);
  assert.equal(h.state.notes, notes);
  assert.equal(h.player.position(), 3.25);
  assert.equal(h.bufferChanges, buffers);
  assert.equal(h.workspaceEntries, entries);
});

test('failed library reopen stays in the library with an actionable error', async () => {
  const {h, pending} = await workspace();
  h.element('tabLibrary').onclick();
  await h.flush();
  h.element('libraryList').children[0].onclick({target:{tagName:'DIV'}});
  const previous = h.stream;
  pending.metadata[0].resolve(reply({detail:'no job saved'}, false));
  await h.flush();
  assert.equal(h.stream, previous);
  assert.equal(h.state.jobId, null);
  assert.equal(h.state.view, 'library');
  assert.ok(h.element('banners').children.some(el => /Could not open job.*no job saved/.test(el.textContent)));
});

test('zero-note replay builds its workspace only once', async () => {
  const {h, pending} = await workspace();
  h.element('tabLibrary').onclick();
  await h.flush();
  h.element('libraryList').children[0].onclick({target:{tagName:'DIV'}});
  pending.metadata[0].resolve(reply(job));
  await h.flush();
  h.emit({type:'job_complete', instruments:[], ...job});
  const entries = h.workspaceEntries;
  await new Promise(resolve => setTimeout(resolve, 450));
  assert.equal(h.workspaceEntries, entries);
});

test('velocities event populates note.velocity, clamps, ignores invalid values, and redraws mounted roll', async () => {
  const h = await appHarness((url) => {
    if (url === '/api/jobs') return Promise.resolve(reply({id:'vel-job'}));
  }, {musescore:true, separation_available:true});
  h.state.file = new Blob(['audio']);
  h.element('goBtn').onclick();
  await h.flush();
  h.emit({type:'job_start', duration_s:2});
  h.emit({type:'banner', kind:'separation_fallback', message:'Pre-separation unavailable; continuing on full mix.'});
  h.emit({type:'start', index:0, pitch:60, start_time:0.1, instrument:'acoustic_piano'});
  h.emit({type:'end', start_event_index:0, end_time:0.4});
  h.emit({type:'start', index:1, pitch:64, start_time:0.5, instrument:'acoustic_piano'});
  h.emit({type:'end', start_event_index:1, end_time:0.8});
  h.emit({type:'start', index:2, pitch:67, start_time:0.9, instrument:'acoustic_piano'});
  h.emit({type:'end', start_event_index:2, end_time:1.2});
  h.emit({type:'start', index:3, pitch:72, start_time:1.3, instrument:'acoustic_piano'});
  h.emit({type:'end', start_event_index:3, end_time:1.6});
  h.emit({type:'velocities', values:{
    '0': 92, '1': 0, '2': 200, '3': 'bad', '': 80, '1.5': 80, 'nope': 80,
  }});
  h.emit({type:'job_complete', instruments:['acoustic_piano'], ...job, pre_separate:1, separation_meta:null, note_count:4});
  assert.equal(h.state.view, 'workspace');
  assert.equal(h.state.notes.get(0).velocity, 92);
  assert.equal(h.state.notes.get(1).velocity, 1);
  assert.equal(h.state.notes.get(2).velocity, 127);
  assert.equal(h.state.notes.get(3).velocity, undefined);
  assert.ok(h.element('banners').children.some(el => /Pre-separation unavailable/.test(el.textContent)));
  assert.equal(h.element('preSepBadge').classList.contains('hidden'), true);

  // Late velocities update triggers dirty flag + redraw on the mounted roll.
  h.state.es = h.stream;
  const drawsBefore = h.roll.drawCount;
  h.emit({type:'velocities', values:{'3': 55, '0': Infinity, '1': NaN, '2': false}});
  assert.equal(h.state.notes.get(3).velocity, 55);
  assert.equal(h.state.notes.get(0).velocity, 92);
  assert.equal(h.state.notes.get(1).velocity, 1);
  assert.equal(h.state.notes.get(2).velocity, 127);
  assert.equal(h.roll._layerDirty, true);
  assert.equal(h.roll.drawCount, drawsBefore + 1);
});

test('pre_separate control respects separation_available, sends FormData, and shows badge on replay', async () => {
  const sent = [];
  const hOff = await appHarness((url, options) => {
    if (url === '/api/jobs') { sent.push(options.body.get('pre_separate')); return Promise.resolve(reply({id:'j-off'})); }
  }, {separation_available:false});
  assert.equal(hOff.element('preSepCheck').disabled, true);
  assert.equal(hOff.element('preSepCheck').checked, false);
  assert.match(hOff.element('preSepHint').textContent, /earforge\[separate\]/);
  hOff.state.file = new Blob(['audio']);
  hOff.element('preSepCheck').checked = true; // even if forced on while disabled, stays false
  hOff.element('goBtn').onclick();
  await hOff.flush();
  assert.equal(sent[0], 'false');

  const meta = {stages_run:['bs_roformer', 'htdemucs_ft'], bleed_metric_db:-42.3, residual_energy_db:-80.1};
  const hOn = await appHarness((url, options) => {
    if (url === '/api/jobs') { sent.push(options.body.get('pre_separate')); return Promise.resolve(reply({id:'j-on'})); }
    if (url === '/api/library') return Promise.resolve(reply({jobs:[{...job, id:'j-on', source_name:'sep.wav', model:'medium', created_at:'today', pre_separate:1, separation_meta:meta}]}));
    if (url === '/api/jobs/j-on') return Promise.resolve(reply({...job, id:'j-on', pre_separate:1, separation_meta:meta}));
  }, {separation_available:true});
  assert.equal(hOn.element('preSepCheck').disabled, false);
  assert.equal(hOn.element('preSepHint').textContent, '');
  hOn.state.file = new Blob(['audio']);
  hOn.element('preSepCheck').checked = true;
  hOn.element('goBtn').onclick();
  await hOn.flush();
  assert.equal(sent[1], 'true');

  // Reopen from library and replay velocities before job_complete.
  hOn.element('tabLibrary').onclick();
  await hOn.flush();
  hOn.element('libraryList').children[0].onclick({target:{tagName:'DIV'}});
  await hOn.flush();
  hOn.emit({type:'start', index:0, pitch:40, start_time:0.2, instrument:'electric_bass'});
  hOn.emit({type:'end', start_event_index:0, end_time:0.6});
  hOn.emit({type:'velocities', values:{'0':120}});
  hOn.emit({type:'job_complete', instruments:['electric_bass'], ...job, id:'j-on', note_count:1, pre_separate:1, separation_meta:meta});
  assert.equal(hOn.state.notes.get(0).velocity, 120);
  assert.equal(hOn.element('preSepBadge').classList.contains('hidden'), false);
  assert.equal(hOn.element('preSepBadge').textContent, 'Pre-separated');
  assert.match(hOn.element('preSepBadge').title, /bs_roformer -> htdemucs_ft/);
  assert.match(hOn.element('preSepBadge').title, /bleed -42\.3 dB/);
});
