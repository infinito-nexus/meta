// graphRenderer.js

import * as THREE from './vendor/three.module.js';

/**
 * @param {string} text  what a tooltip says; the graph library writes a plain string as HTML
 */
function tooltip(text) {
  const shown = document.createElement('span');
  shown.textContent = text;
  return shown;
}

/**
 * Renders a 3D force‑directed graph into a given container,
 * and makes sure the graph always fills the visible viewport
 * (even when DevTools opens/closes, iframe resizes, etc.).
 */
export class GraphRenderer {
  /**
   * @param {string} containerId        ID of the DIV to mount the graph into
   * @param {import('./selectionManager.js').SelectionManager} selectionManager  Provides node color logic
   */
  constructor(containerId, selectionManager) {
    // 1) Store references
    this.container        = document.getElementById(containerId);
    this.selectionManager = selectionManager;
    this._listeners       = {};
    this._front           = true;
    this._seeThrough      = false;
    this._drawing         = true;
    this._settled         = false;

    // 2) Instantiate the ForceGraph3D and attach it
    this.graph = ForceGraph3D()(this.container)
      .linkDirectionalArrowLength(4)
      .linkDirectionalArrowRelPos(1)
      .nodeLabel(d => tooltip(d.id))
      .linkColor(l => {
        if (l.kind === 'run_after') return '#ff9f1c';
        if (l.kind === 'role_dependency') return '#4682b4';
        return l.optional ? '#cfcfcf' : '#8a8a8a';
      })
      .linkLabel(l => tooltip(`${l.kind}${l.optional ? ' (0..1)' : ''}${l.via ? ' via ' + l.via : ''}`))
      .onNodeClick(node => {
        // Forward click event upstream
        this.selectionManager.setSelected(node.id);
        this._emit('nodeClicked', { node });
      })
      .onBackgroundClick(() => this._emit('backgroundClicked', {}))
      .onNodeHover(node => this._emit('nodeHovered', { node }))
      .onNodeDrag(() => { this._settled = false; })
      .onEngineStop(() => { this._settled = true; })
      .nodeColor(d => this.selectionManager.getColor(d.id))
      .nodeThreeObjectExtend(true)
      .nodeThreeObject(d => this._loadingSprite(d));

    // 3) Resize helper: always use viewport dimensions
    this._resizeGraph = () => {
      if (!this._drawing) return;
      // Use window.innerWidth/innerHeight so opening DevTools (which shrinks viewport)
      // is always captured
      const width  = window.innerWidth;
      const height = window.innerHeight;
      if (this.graph.width() !== width) this.graph.width(width);
      if (this.graph.height() !== height) this.graph.height(height);
    };

    // 4) Initial resize
    this._resizeGraph();

    // 5) Listen for window resize events (fired when DevTools toggles)
    window.addEventListener('resize', this._resizeGraph);
    window.addEventListener('orientationchange', this._resizeGraph);

    // 6) If available, also listen to visualViewport (more granular)
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', this._resizeGraph);
    }

    // 7) Poll as a final fallback (in case some resize events aren’t firing)
    this._last = { w: window.innerWidth, h: window.innerHeight };
    this._pollId = setInterval(() => {
      const w = window.innerWidth;
      const h = window.innerHeight;
      if (w !== this._last.w || h !== this._last.h) {
        this._last = { w, h };
        this._resizeGraph();
      }
    }, 200);
  }

  // A small ⏳ sprite floating over a node that is still pending expansion;
  // null for already-expanded nodes so they render as the plain sphere.
  _loadingSprite(node) {
    if (this.selectionManager.loadedRoles.has(node.id)) return null;
    if (!this._loadingTexture) {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 64;
      const ctx = canvas.getContext('2d');
      ctx.font = '48px serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('⏳', 32, 34);
      this._loadingTexture = new THREE.CanvasTexture(canvas);
    }
    const sprite = /** @type {any} */ (
      new THREE.Sprite(
        new THREE.SpriteMaterial({ map: this._loadingTexture, depthWrite: false })
      )
    );
    sprite.scale.set(8, 8, 1);
    sprite.position.set(0, 8, 0);
    return sprite;
  }

  /**
   * Subscribe to renderer events (e.g. 'nodeClicked').
   */
  on(event, fn) {
    (this._listeners[event] = this._listeners[event] || []).push(fn);
  }

  _emit(event, detail) {
    (this._listeners[event] || []).forEach(fn => fn(detail));
  }

  /**
   * Merge new nodes & links into the existing graph without duplicates.
   */
  mergeData(data) {
    const current = this.graph.graphData();
    const map     = new Map(current.nodes.map(n => [n.id, n]));

    data.nodes.forEach(n => {
      if (!map.has(n.id)) map.set(n.id, n);
    });
    this._settled = false;
    this.graph.graphData({
      nodes: [...map.values()],
      links: [...current.links, ...data.links],
    });
  }

  /**
   * Re-apply node colors and loading sprites (a node that just expanded
   * loses its ⏳; a newly appeared neighbor gains one).
   */
  refreshColors() {
    this.graph
      .nodeColor(d => this.selectionManager.getColor(d.id))
      .nodeThreeObject(d => this._loadingSprite(d));
  }

  setLinksVisible(visible) {
    this.graph.linkVisibility(visible);
  }

  // Args:
  //   front: whether the graph is the view on screen rather than a table.
  setFront(front) {
    this._front = front;
    this._applyDrawing();
  }

  // Args:
  //   on: whether the visitor made the views transparent enough to look
  //     through a table at the graph behind it.
  setSeeThrough(on) {
    this._seeThrough = on;
    this._applyDrawing();
  }

  _applyDrawing() {
    const drawing = this._front || this._seeThrough;
    if (drawing === this._drawing) return;
    this._drawing = drawing;
    if (!drawing) {
      this.graph.pauseAnimation();
      return;
    }
    this._resizeGraph();
    if (!this._settled) this.graph.d3ReheatSimulation();
    this.graph.resumeAnimation();
  }

  // Args:
  //   percent: zoom level, 100 being the distance the first call recorded.
  //     Measured from that same place every time, so levels do not compound.
  setZoom(percent) {
    const cam = this.graph.camera();
    if (!this.baseDistance) this.baseDistance = cam.position.z || 300;
    cam.position.z = this.baseDistance * (100 / Math.max(percent, 1));
    this.graph.cameraPosition(cam.position, 300);
  }

  /**
   * Clean up listeners/pollers if needed.
   */
  destroy() {
    window.removeEventListener('resize', this._resizeGraph);
    window.removeEventListener('orientationchange', this._resizeGraph);
    if (window.visualViewport) {
      window.visualViewport.removeEventListener('resize', this._resizeGraph);
    }
    clearInterval(this._pollId);
  }
}

// Expose globally
