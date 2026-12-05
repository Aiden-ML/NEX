/**
 * Adapted from FinRobot Equity's web_app/templates/login.html.
 * Copyright 2024-2026 AI4Finance Foundation.
 * SPDX-License-Identifier: Apache-2.0
 * Modified for TypeScript, scoped mounting and idle rendering in NEX.
 */

type Point = { x: number; y: number };
type SpringNode = Point & { vx: number; vy: number };

const strandCount = 12;
const nodesPerStrand = 30;
const damping = 0.25;
const tension = 0.98;
const frameInterval = 1000 / 60;

class Strand {
  private readonly spring: number;
  private readonly friction: number;
  private readonly nodes: SpringNode[];

  constructor(spring: number, origin: Point) {
    this.spring = spring + 0.1 * Math.random() - 0.02;
    this.friction = 0.5 + 0.01 * Math.random() - 0.002;
    this.nodes = Array.from({ length: nodesPerStrand }, () => ({ ...origin, vx: 0, vy: 0 }));
  }

  update(pointer: Point) {
    let spring = this.spring;
    let moving = false;
    const head = this.nodes[0];
    head.vx += (pointer.x - head.x) * spring;
    head.vy += (pointer.y - head.y) * spring;
    for (let index = 0; index < this.nodes.length; index++) {
      const node = this.nodes[index];
      const previous = this.nodes[index - 1];
      if (previous) {
        node.vx += (previous.x - node.x) * spring + previous.vx * damping;
        node.vy += (previous.y - node.y) * spring + previous.vy * damping;
      }
      node.vx *= this.friction;
      node.vy *= this.friction;
      node.x += node.vx;
      node.y += node.vy;
      spring *= tension;
      moving ||=
        Math.abs(node.x - pointer.x) > 0.15 ||
        Math.abs(node.y - pointer.y) > 0.15 ||
        Math.abs(node.vx) > 0.15 ||
        Math.abs(node.vy) > 0.15;
    }
    return moving;
  }

  draw(context: CanvasRenderingContext2D) {
    const [head] = this.nodes;
    const endIndex = this.nodes.length - 1;
    context.beginPath();
    context.moveTo(head.x, head.y);
    for (let index = 1; index < endIndex - 1; index++) {
      const control = this.nodes[index];
      const next = this.nodes[index + 1];
      context.quadraticCurveTo(
        control.x,
        control.y,
        (control.x + next.x) / 2,
        (control.y + next.y) / 2
      );
    }
    const control = this.nodes[endIndex - 1];
    const tail = this.nodes[endIndex];
    context.quadraticCurveTo(control.x, control.y, tail.x, tail.y);
    context.stroke();
  }
}

/** Run the FinRobot spring simulation from viewport coordinates. Reset it on resize or unmount. */
export function createCursorTrail(context: CanvasRenderingContext2D) {
  let pointer: Point = { x: 0, y: 0 };
  let strands: Strand[] = [];
  let frame = 0;
  let lastTime = 0;
  let phase = Math.random() * 2 * Math.PI;

  function clear() {
    context.globalCompositeOperation = 'source-over';
    context.clearRect(0, 0, window.innerWidth, window.innerHeight);
  }

  function render(time: number) {
    if (lastTime && time - lastTime < frameInterval - 0.5) {
      frame = requestAnimationFrame(render);
      return;
    }
    lastTime = time;
    phase += 0.0015;
    const lightness = 50 + Math.sin((285 + Math.sin(phase) * 85) * 0.01) * 30;
    clear();
    context.globalCompositeOperation = 'lighter';
    context.strokeStyle = `hsl(0 0% ${lightness}% / 0.15)`;
    context.lineWidth = 1;
    let moving = false;
    for (const strand of strands) {
      moving = strand.update(pointer) || moving;
      strand.draw(context);
    }
    frame = moving ? requestAnimationFrame(render) : 0;
    if (!moving) {
      clear();
    }
  }

  return {
    move(point: Point) {
      pointer = point;
      if (!strands.length) {
        strands = Array.from(
          { length: strandCount },
          (_, index) => new Strand(0.4 + (index / strandCount) * 0.025, point)
        );
      }
      if (!frame) {
        lastTime = 0;
        frame = requestAnimationFrame(render);
      }
    },
    reset() {
      cancelAnimationFrame(frame);
      frame = 0;
      strands = [];
      clear();
    },
  };
}
