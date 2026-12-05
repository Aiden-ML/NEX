'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { createCursorTrail } from '@/lib/cursor-trail';
import { useReducedMotion, useViewportSize } from '@/lib/ui-hooks';
import { useUiText } from '@/lib/ui-text';
import styles from './SignInPage.module.css';

const desktopWidth = 1024;
const captions = ['企业知识检索', '行业与竞品调研', '财务与年报分析', '全链路评测'];

/** Feed the trail with mouse coordinates from both the page and the isolated robot stage. */
function useCursorTrail(
  canvas: RefObject<HTMLCanvasElement | null>,
  cursor: RefObject<HTMLSpanElement | null>,
  frame: RefObject<HTMLIFrameElement | null>,
  enabled: boolean
) {
  useEffect(() => {
    if (!enabled) {
      return;
    }
    const layer = canvas.current;
    const dot = cursor.current;
    const context = layer?.getContext('2d');
    if (!layer || !dot || !context) {
      return;
    }
    const trail = createCursorTrail(context);

    function resize() {
      if (!layer || !context) {
        return;
      }
      layer.width = window.innerWidth;
      layer.height = window.innerHeight;
      trail.reset();
    }

    function move(x: number, y: number) {
      if (!dot) {
        return;
      }
      dot.style.translate = `${x}px ${y}px`;
      dot.hidden = false;
      trail.move({ x, y });
    }

    function hide() {
      if (dot) {
        dot.hidden = true;
      }
      trail.reset();
    }

    function hideOutsideViewport(x: number, y: number) {
      if (x <= 0 || y <= 0 || x >= window.innerWidth || y >= window.innerHeight) {
        hide();
      }
    }

    function onPointer(event: PointerEvent) {
      if (event.pointerType === 'mouse') {
        move(event.clientX, event.clientY);
        const viewer = frame.current;
        if (viewer?.contentWindow) {
          const bounds = viewer.getBoundingClientRect();
          // The sandbox's opaque origin requires "*" for these relative coordinates.
          viewer.contentWindow.postMessage(
            {
              type: 'nex-parent-pointer',
              x: event.clientX - bounds.left,
              y: event.clientY - bounds.top,
            },
            '*'
          );
        }
      }
    }

    function onPointerOut(event: PointerEvent) {
      if (event.pointerType === 'mouse' && !event.relatedTarget) {
        hideOutsideViewport(event.clientX, event.clientY);
      }
    }

    function onFramePointer(event: MessageEvent) {
      const viewer = frame.current;
      if (!viewer || event.source !== viewer.contentWindow || event.origin !== 'null') {
        return;
      }
      const { type, x, y } = event.data ?? {};
      if (!Number.isFinite(x) || !Number.isFinite(y)) {
        return;
      }
      const bounds = viewer.getBoundingClientRect();
      if (type === 'nex-login-robot-pointer-leave') {
        hideOutsideViewport(bounds.left + x, bounds.top + y);
        return;
      }
      if (type !== 'nex-login-robot-pointer') {
        return;
      }
      if (x >= 0 && x <= bounds.width && y >= 0 && y <= bounds.height) {
        move(bounds.left + x, bounds.top + y);
      }
    }

    resize();
    window.addEventListener('resize', resize);
    window.addEventListener('blur', hide);
    window.addEventListener('pointermove', onPointer, { passive: true });
    window.addEventListener('pointerout', onPointerOut);
    window.addEventListener('message', onFramePointer);
    return () => {
      hide();
      window.removeEventListener('resize', resize);
      window.removeEventListener('blur', hide);
      window.removeEventListener('pointermove', onPointer);
      window.removeEventListener('pointerout', onPointerOut);
      window.removeEventListener('message', onFramePointer);
    };
  }, [canvas, cursor, enabled, frame]);
}

/** Show the original scene used by FinRobot with a local still image fallback. */
export function SignInRobot({ cursorLayer }: { cursorLayer: HTMLDivElement | null }) {
  const t = useUiText();
  const { width } = useViewportSize();
  const reduceMotion = useReducedMotion();
  const isDesktop = width === 0 || width >= desktopWidth;

  return (
    <section className={styles.intro} aria-label={t('平台功能')}>
      {isDesktop && !reduceMotion ? (
        <RobotStage cursorLayer={cursorLayer} />
      ) : (
        <div className={styles.robotFallback} aria-hidden />
      )}
      <div className={styles.introCopy}>
        <h2 className="sr-only">{t('企业知识检索、业务调研与全链路评测')}</h2>
        <div className={styles.captions} aria-hidden>
          {captions.map((caption) => (
            <span key={caption}>{t(caption)}</span>
          ))}
        </div>
        <p>{t('管理数据资产，基于可信来源获取答案，追踪每次评测。')}</p>
        <p className={styles.robotAttribution}>
          <a
            href="https://community.spline.design/file/615b9422-9985-43f6-8593-d7d7bc3b0be1"
            target="_blank"
            rel="noreferrer"
          >
            NEXBOT · aximoris
          </a>
          {' · '}
          <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">
            CC BY 4.0
          </a>
        </p>
      </div>
    </section>
  );
}

function RobotStage({ cursorLayer }: { cursorLayer: HTMLDivElement | null }) {
  const t = useUiText();
  const viewer = useRef<HTMLIFrameElement>(null);
  const trail = useRef<HTMLCanvasElement>(null);
  const cursor = useRef<HTMLSpanElement>(null);
  const [isReady, setReady] = useState(false);
  useCursorTrail(trail, cursor, viewer, Boolean(cursorLayer));

  useEffect(() => {
    function onSceneReady(event: MessageEvent) {
      const frame = viewer.current?.contentWindow;
      if (
        frame &&
        event.source === frame &&
        event.origin === 'null' &&
        event.data?.type === 'nex-login-robot-ready'
      ) {
        setReady(true);
      }
    }

    window.addEventListener('message', onSceneReady);
    requestRobotReady(viewer.current);
    return () => {
      window.removeEventListener('message', onSceneReady);
    };
  }, []);

  return (
    <>
      {!isReady && <div className={styles.robotFallback} aria-hidden />}
      <iframe
        ref={viewer}
        title={t('NEX 交互机器人')}
        src="/brand/sign-in-robot.html"
        className={styles.robot}
        sandbox="allow-scripts"
        data-ready={isReady}
        onLoad={(event) => requestRobotReady(event.currentTarget)}
        tabIndex={-1}
      />
      {cursorLayer &&
        createPortal(
          <>
            <canvas ref={trail} className={styles.trail} />
            <span ref={cursor} className={styles.cursorDot} hidden />
          </>,
          cursorLayer
        )}
    </>
  );
}

function requestRobotReady(frame: HTMLIFrameElement | null) {
  // The sandbox has an opaque origin. The handshake contains no account data.
  frame?.contentWindow?.postMessage({ type: 'nex-login-robot-ping' }, '*');
}
