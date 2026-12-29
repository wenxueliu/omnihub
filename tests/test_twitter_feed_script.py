from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "omnihub"
    / "platforms"
    / "twitter"
    / "scripts"
    / "read.js"
)

HARNESS = r"""
const fs = require('fs');
const code = fs.readFileSync(process.argv[1], 'utf8');
const pages = [
  ['/a/status/1', '/b/status/2'],
  ['/c/status/3', '/d/status/4'],
  ['/e/status/5'],
];
let loaded = 0;
let cells = [];
const store = new Map();
function makeCell(coordinate) {
  return {
    getAttribute(name) { return name === 'data-href' ? coordinate : null; },
    querySelector(sel) {
      if (sel === '[id$="-text"]') return { innerText: 'text ' + coordinate };
      if (sel === '[id$="-author"]') return { innerText: 'author' };
      if (sel === '[id$="-time"]') return { innerText: '1h' };
      return null;
    },
  };
}
function loadNext() {
  if (loaded < pages.length) {
    cells = cells.concat(pages[loaded].map(makeCell));
    loaded += 1;
  }
}
loadNext();
global.window = { scrollTo() { loadNext(); } };
global.location = { pathname: '/home', href: 'https://x.com/home', hash: '', origin: 'https://x.com' };
global.document = {
  body: { innerText: '' },
  documentElement: { scrollHeight: 1000 },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === 'div[role="article"][data-href]' || sel === 'article') return cells;
    return [];
  },
};
global.localStorage = {
  getItem(k) { return store.has(k) ? store.get(k) : null; },
  setItem(k, v) { store.set(k, String(v)); },
  removeItem(k) { store.delete(k); },
};
store.set('omnihub:twitter:home:coordinates', JSON.stringify({ coordinates: ['/c/status/3'] }));
(async () => {
  const result = JSON.parse(await eval(code));
  const stored = JSON.parse(store.get('omnihub:twitter:home:coordinates'));
  console.log(JSON.stringify({
    coordinates: result.entries.map(entry => entry.coordinate),
    boundary_marked: result.entries[result.entries.length - 1].previous_position === true,
    reached_previous: result.reached_previous,
    stored_coordinates: stored.coordinates,
  }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_twitter_home_feed_script_scrolls_and_stops_at_recorded_coordinate() -> None:
    completed = subprocess.run(
        ["node", "-e", HARNESS, str(SCRIPT)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    payload = json.loads(completed.stdout)
    assert payload["coordinates"] == ["/a/status/1", "/b/status/2", "/c/status/3"]
    assert payload["boundary_marked"] is True
    assert payload["reached_previous"] is True
    assert payload["stored_coordinates"] == ["/a/status/1", "/b/status/2", "/c/status/3"]
