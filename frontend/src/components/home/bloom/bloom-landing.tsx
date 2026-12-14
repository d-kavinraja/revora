'use client';

import { useEffect, useRef } from 'react';
import { gsap } from 'gsap';
import { Observer } from 'gsap/Observer';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import Lenis from 'lenis';

import { BloomHero } from './bloom-hero';
import { BloomStats } from './bloom-stats';
import { BloomPreview } from './bloom-preview';
import { BloomModels } from './bloom-models';
import { BloomLoop } from './bloom-loop';
import { BloomSetup } from './bloom-setup';
import { BloomDesktop } from './bloom-desktop';
import { BloomCta } from './bloom-cta';
import { BloomFooter } from './bloom-footer';
import { buildGlass, buildPetals, buildSqFields, startGlassFlicker } from './bloom-motion';

import './bloom.css';

/**
 * Bloom landing orchestrator.
 *
 * Owns the intro zoom-out timeline, Lenis smooth scroll, and every
 * ScrollTrigger used by the page. Everything is created inside gsap contexts
 * (and a gsap.matchMedia) so navigating away from `/` reverts pins, tweens,
 * tickers and the scroll lock without leaking into /chat, /dashboard or /admin.
 */
export function BloomLanding() {
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    // A reload must start at the top. Browsers otherwise restore the previous
    // scroll offset before the intro runs, which leaves the hero cropped and
    // every pinned ScrollTrigger mis-aligned. Deep links (`/#setup`) are kept.
    const initialHash = window.location.hash;
    const previousScrollRestoration = history.scrollRestoration;
    if ('scrollRestoration' in history) {
      history.scrollRestoration = 'manual';
    }
    if (!initialHash) {
      window.scrollTo(0, 0);
    }

    gsap.registerPlugin(ScrollTrigger, Observer);
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const heroVideo = root.querySelector<HTMLVideoElement>('#heroVideo');

    // `autoPlay` renders in SSR; stop the moving hero for reduced-motion users
    // as soon as we can, leaving the stable poster/first frame in place.
    if (reduceMotion && heroVideo) {
      heroVideo.pause();
      heroVideo.currentTime = 0;
      heroVideo.removeAttribute('autoplay');
    }

    document.body.classList.add('bloom-page');

    // ── Lenis smooth scroll ────────────────────────────────────────────────
    const lenis = new Lenis({
      duration: 1.25,
      easing: (t: number) => Math.min(1, 1.001 - Math.pow(2, -10 * t)),
      smoothWheel: true,
    });
    lenis.on('scroll', ScrollTrigger.update);
    const tick = (time: number) => lenis.raf(time * 1000);
    gsap.ticker.add(tick);
    gsap.ticker.lagSmoothing(0);

    // Anchor links scroll through Lenis; external + route links untouched.
    // A jump can pass straight through the pinned #loop, so the step gate is
    // muted for the duration of the glide instead of snapping back.
    let suppressGateUntil = 0;
    let hashTimer = 0;
    // Clicks during the intro are queued: Lenis is stopped until the timeline
    // finishes, so an immediate scrollTo would be discarded.
    let pendingAnchor: string | null = null;
    // Pin spacers are injected by ScrollTrigger.refresh(), which happens after
    // the first paint. Lenis caches its scroll limit before that, so a jump
    // made without re-measuring lands one viewport short (or clamps at the
    // pre-pin document height). Every hash jump therefore goes through this
    // single deferred path: refresh, resize, then scroll.
    const jumpToHash = (hash: string, immediate: boolean): boolean => {
      const section = document.querySelector(hash);
      if (!section) return false;
      suppressGateUntil = performance.now() + 2400;
      releaseLoopGate?.();
      hashTimer = window.setTimeout(() => {
        ScrollTrigger.refresh();
        lenis.resize();
        lenis.scrollTo(
          section as HTMLElement,
          immediate ? { immediate: true, force: true } : { duration: 1.2, force: true },
        );
      }, 120);
      return true;
    };
    const onAnchorClick = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest?.('a[href^="#"]');
      if (!anchor) return;
      const href = anchor.getAttribute('href');
      if (!href || href.length < 2) return;
      if (!document.querySelector(href)) return;
      event.preventDefault();
      if (root.hasAttribute('data-intro')) {
        pendingAnchor = href;
        return;
      }
      jumpToHash(href, false);
    };
    root.addEventListener('click', onAnchorClick);

    // Scroll setup lives in its own context so it can be created either
    // synchronously (reduced motion) or after the intro completes.
    let scrollCtx: ReturnType<typeof gsap.context> | null = null;
    let media: gsap.MatchMedia | null = null;

    // #loop step-gate handles, kept at effect scope so the anchor handler and
    // unmount cleanup can always release the wheel lock.
    let stepObserver: Observer | null = null;
    let releaseLoopGate: (() => void) | null = null;

    const setupScroll = () => {
      // ── Counters ─────────────────────────────────────────────────────────
      const proxy = { p: 0 };
      const setCounters = (p: number) => {
        root.querySelectorAll<HTMLElement>('.card').forEach((card) => {
          const value = card.querySelector('b');
          if (!value) return;
          const to = parseFloat(card.dataset.to ?? '0');
          const dec = parseInt(card.dataset.dec ?? '0', 10);
          const suf = card.dataset.suf ?? '';
          value.textContent = (to * p).toFixed(dec) + suf;
        });
      };

      // ── Hero parallax ────────────────────────────────────────────────────
      const heroTl = gsap.timeline({
        scrollTrigger: { trigger: '#hero', start: 'top top', end: 'bottom top', scrub: true },
      });
      heroTl.to('#heroTitle', { yPercent: -60, ease: 'none' }, 0);
      root.querySelectorAll<HTMLElement>('#hero [data-par]').forEach((el) => {
        heroTl.to(el, { y: Number(el.dataset.par ?? 0) * 2, ease: 'none' }, 0);
      });
      heroTl.to('.hero-media', { yPercent: 8, ease: 'none' }, 0);

      // ── Generic reveals ──────────────────────────────────────────────────
      gsap.utils.toArray<HTMLElement>('.reveal').forEach((el) => {
        gsap.from(el, {
          opacity: 0,
          y: 16,
          duration: 0.8,
          ease: 'power3.out',
          scrollTrigger: { trigger: el, start: 'top 85%' },
        });
      });

      // ── Word reveals (stats / loop / cta) ────────────────────────────────
      gsap.utils.toArray<HTMLElement>(
        '#stats .split, #preview .split, #models .split, #loop .split, #setup .split, #desktop .split, #cta .split',
      ).forEach((el) => {
        gsap.from(el.querySelectorAll('.w'), {
          opacity: 0,
          y: 22,
          filter: 'blur(8px)',
          duration: 0.9,
          stagger: 0.06,
          ease: 'power3.out',
          scrollTrigger: { trigger: el, start: 'top 80%' },
        });
      });

      // ── Showcase card entrances (preview + models) ──────────────────────
      const showcaseGroups = [
        { selector: '#preview .reveal-card', stagger: 0.12 },
        { selector: '#models .model-card', stagger: 0.12 },
        { selector: '#setup .model-card', stagger: 0.12 },
        { selector: '#desktop .model-card', stagger: 0.12 },
      ] as const;
      showcaseGroups.forEach(({ selector, stagger }) => {
        const cards = gsap.utils.toArray<HTMLElement>(selector);
        if (!cards.length) return;
        if (reduceMotion) {
          gsap.set(cards, { clearProps: 'all' });
          return;
        }
        gsap.from(cards, {
          y: 44,
          scale: 0.97,
          opacity: 0,
          filter: 'blur(6px)',
          duration: 0.95,
          stagger,
          ease: 'power3.out',
          // Drop inline styles so equal-height footers keep one baseline.
          clearProps: 'transform,opacity,filter',
          scrollTrigger: {
            trigger: cards[0].closest('section') ?? selector,
            start: 'top 78%',
          },
        });
      });

      if (!reduceMotion) {
        // Inner rows settle just after their cards.
        const rows = gsap.utils.toArray<HTMLElement>(
          '#preview .pipeline-list li, #preview .finding',
        );
        if (rows.length) {
          gsap.from(rows, {
            y: 16,
            opacity: 0,
            duration: 0.65,
            stagger: 0.07,
            ease: 'power3.out',
            clearProps: 'transform,opacity',
            scrollTrigger: { trigger: '#preview', start: 'top 74%' },
          });
        }

        // Scrubbed watercolor parallax, matching the hero and #loop clouds.
        gsap.to('.preview-cloud', {
          x: -55,
          y: 24,
          ease: 'none',
          scrollTrigger: { trigger: '#preview', start: 'top bottom', end: 'bottom top', scrub: 1 },
        });
        gsap.to('.models-cloud', {
          x: 55,
          y: 24,
          ease: 'none',
          scrollTrigger: { trigger: '#models', start: 'top bottom', end: 'bottom top', scrub: 1 },
        });
        gsap.to('.setup-cloud', {
          x: -45,
          y: 20,
          ease: 'none',
          scrollTrigger: { trigger: '#setup', start: 'top bottom', end: 'bottom top', scrub: 1 },
        });
      }

      // ── Glass flicker (after the intro entrance has settled) ────────────
      if (!reduceMotion) startGlassFlicker(root);

      // ── Responsive scroll behaviors ─────────────────────────────────────
      media = gsap.matchMedia();

      media.add('(min-width: 901px)', () => {
        gsap.from('.card', {
          y: 40,
          opacity: 0,
          duration: 0.8,
          stagger: 0.08,
          ease: 'power3.out',
          scrollTrigger: { trigger: '.cards', start: 'top 70%' },
        });

        // Pinned stats: the tree rises behind the cards and the frosted logo
        // band while the section is pinned. The counters are NOT part of the
        // scrub — they run once, time-based, as the cards enter the view, so
        // they never sit at "0% Findings Verified" while waiting for scroll.
        gsap.fromTo(
          '#tree',
          { yPercent: 75 },
          {
            yPercent: 6,
            ease: 'none',
            scrollTrigger: { trigger: '#stats', start: 'top top', end: '+=120%', pin: true, scrub: 1 },
          },
        );
        gsap.to(proxy, {
          p: 1,
          duration: 1.8,
          ease: 'power2.out',
          onUpdate: () => setCounters(proxy.p),
          scrollTrigger: { trigger: '#stats', start: 'top 60%', once: true },
        });
      });

      media.add('(max-width: 900px)', () => {
        gsap.from('.card', {
          y: 30,
          opacity: 0,
          duration: 0.8,
          stagger: 0.08,
          ease: 'power3.out',
          scrollTrigger: { trigger: '.cards', start: 'top 85%' },
        });
        gsap.to(proxy, {
          p: 1,
          duration: 2,
          ease: 'power2.out',
          onUpdate: () => setCounters(proxy.p),
          scrollTrigger: { trigger: '.cards', start: 'top 80%' },
        });
        gsap.fromTo(
          '#tree',
          { yPercent: 40 },
          {
            yPercent: 0,
            ease: 'none',
            scrollTrigger: { trigger: '#stats', start: 'top bottom', end: 'bottom top', scrub: true },
          },
        );
      });

      media.add('(min-width: 761px)', () => {
        // Discrete step gate: one completed transition per scroll gesture.
        const panels = gsap.utils.toArray<HTMLElement>('.panel');
        const gateRef = {
          activeIndex: 0 as 0 | 1 | 2,
          isGateActive: false,
          isTransitioning: false,
          releaseUntil: 0,
          // A locked gate hands scrolling back only once the minimum hold has
          // elapsed AND wheel/touch input has gone quiet, so one long trackpad
          // fling can never fire a second step.
          lockUntil: 0,
          // When the entry glide should be parked (performance.now()); 0 = none.
          glideStopAt: 0,
          // The scroll offset the locked pin is held at (snap target).
          scrollTarget: null as number | null,
        };
        const disposers: Array<() => void> = [];

        // Input-activity timestamps: the quiet-period unlock and the panel
        // hover suppression both read these.
        const input = { wheel: 0, touch: 0, scroll: 0 };
        const markWheel = () => {
          input.wheel = performance.now();
        };
        const markTouch = () => {
          input.touch = performance.now();
        };
        window.addEventListener('wheel', markWheel, { passive: true, capture: true });
        window.addEventListener('touchmove', markTouch, { passive: true, capture: true });
        disposers.push(
          () => window.removeEventListener('wheel', markWheel, { capture: true }),
          () => window.removeEventListener('touchmove', markTouch, { capture: true }),
        );

        // Unlock check on the shared ticker: cheaper and drift-free versus
        // stacking delayedCalls.
        const gateTick = () => {
          const now = performance.now();
          // Park Lenis once the entry glide has landed: it kept running so the
          // arrival momentum could decay smoothly into the pin boundary (an
          // instant stop there was the visible jerk).
          if (gateRef.glideStopAt && now >= gateRef.glideStopAt) {
            gateRef.glideStopAt = 0;
            lenis.stop();
          }
          if (!gateRef.isTransitioning) return;
          if (now < gateRef.lockUntil) return;
          if (now - input.wheel < 130 || now - input.touch < 220) return;
          gateRef.isTransitioning = false;
        };
        gsap.ticker.add(gateTick);

        const activateIndex = (index: number) => {
          panels.forEach((panel, i) => panel.classList.toggle('is-active', i === index));
        };
        const lockFor = (seconds: number) => {
          gateRef.isTransitioning = true;
          gateRef.lockUntil = Math.max(gateRef.lockUntil, performance.now() + seconds * 1000);
        };
        const releaseGate = () => {
          if (!gateRef.isGateActive) return;
          gateRef.isGateActive = false;
          gateRef.isTransitioning = false;
          gateRef.scrollTarget = null;
          gateRef.glideStopAt = 0; // never park Lenis mid release-scroll
          // Ignore ScrollTrigger callbacks while the programmatic scroll out
          // of the pin is still running, or it would re-engage at step 1.
          gateRef.releaseUntil = performance.now() + 1200;
          stepObserver?.disable();
          lenis.start();
        };
        releaseLoopGate = releaseGate;

        const goToStep = (index: number) => {
          gateRef.activeIndex = index as 0 | 1 | 2;
          activateIndex(index);
          lockFor(0.85); // 0.65s panel slide + 0.2s settle buffer
        };
        const step = (direction: 1 | -1) => {
          if (!gateRef.isGateActive || gateRef.isTransitioning) return;
          const next = gateRef.activeIndex + direction;
          if (next >= 0 && next <= 2) {
            goToStep(next);
            return;
          }
          // First/last step is settled — hand scrolling back to Lenis.
          releaseGate();
          lenis.scrollTo(direction > 0 ? '#setup' : '#models', {
            duration: 0.9,
            force: true,
            lock: true,
          });
        };
        const engageGate = (index: 0 | 1 | 2): boolean => {
          if (performance.now() < suppressGateUntil) return false;
          if (performance.now() < gateRef.releaseUntil) return false;
          gateRef.activeIndex = index;
          gateRef.isGateActive = true;
          activateIndex(index);
          // Lenis MUST be stopped here, synchronously with the gate engaging:
          // the Observer's preventDefault does NOT stop Lenis from processing
          // wheel events (its own virtual-scroll handler only checks its own
          // isStopped/isLocked), so a running Lenis lets the next trackpad
          // batch replace the entry glide and leak momentum past the pin.
          // The stop is followed immediately by the glide in snapToPin, whose
          // exponential-out ease reads as the momentum settling rather than
          // being cut.
          lenis.stop();
          stepObserver?.enable();
          lockFor(0.5);
          return true;
        };

        // Settle the pinned section exactly on its ScrollTrigger boundary.
        // The callbacks fire after the scroll has already passed the trigger;
        // instead of cutting Lenis's momentum and crawling back (which read
        // as a jerk), keep Lenis running and glide the remaining distance into
        // the boundary with its own exponential-out easing — it reads as the
        // momentum settling. Input is locked for the glide; Lenis is parked
        // when it lands (gateTick → glideStopAt).
        const snapToPin = (trigger: ScrollTrigger, direction: 1 | -1) => {
          const target = direction > 0 ? trigger.start : Math.max(0, trigger.end - 1);
          gateRef.scrollTarget = target;
          const delta = Math.abs(window.scrollY - target);
          if (delta <= 3) {
            gateRef.glideStopAt = 0;
            lenis.stop();
            lenis.scrollTo(target, { immediate: true, force: true });
            return;
          }
          // Longer distance → longer settle, so the initial glide speed stays
          // in the ballpark of the momentum it replaces.
          const duration = Math.min(0.8, Math.max(0.35, delta / 150));
          gateRef.glideStopAt = performance.now() + duration * 1000 + 160;
          lockFor(duration + 0.3); // hold the gate until the glide has landed
          lenis.scrollTo(target, { duration, force: true, lock: true });
        };

        // Native scrollbar drags (and any stray native scroll) bypass Lenis;
        // while locked, hold the pin at its snapped offset.
        const guardScroll = () => {
          input.scroll = performance.now(); // hover suppression reads this too
          if (!gateRef.isGateActive || gateRef.isTransitioning) return;
          const target = gateRef.scrollTarget;
          if (target === null) return;
          if (Math.abs(window.scrollY - target) > 4) {
            lenis.scrollTo(target, { immediate: true, force: true });
          }
        };
        window.addEventListener('scroll', guardScroll, { passive: true });
        disposers.push(() => window.removeEventListener('scroll', guardScroll));

        if (!reduceMotion) {
          stepObserver = Observer.create({
            target: window,
            type: 'wheel,touch',
            wheelSpeed: -1,
            tolerance: 14,
            preventDefault: true,
            // wheelSpeed: -1 makes a downward wheel/touch gesture fire onUp.
            onUp: () => step(1),
            onDown: () => step(-1),
          });
          stepObserver.disable();

          const pinTrigger = ScrollTrigger.create({
            trigger: '#loop',
            start: 'top top',
            end: '+=100%',
            pin: true,
            // anticipatePin must stay OFF here: with Lenis smoothing the
            // scroll it pre-engages the pin for a frame during fast flings
            // (fixed ↔ relative toggling = a visible 100px+ flash at the
            // boundary) and can freeze a stale pin state when the gate locks.
            anticipatePin: 0,
            onEnter: (self) => {
              if (!engageGate(0)) return;
              snapToPin(self, 1);
            },
            onEnterBack: (self) => {
              if (!engageGate(2)) return;
              snapToPin(self, -1);
            },
          });

          // While locked, re-align after a resize: refreshing moves the pin
          // boundaries, so re-snap inside the new range.
          let resizeTimer = 0;
          const onResize = () => {
            window.clearTimeout(resizeTimer);
            resizeTimer = window.setTimeout(() => {
              if (!gateRef.isGateActive) return;
              ScrollTrigger.refresh();
              const start = pinTrigger.start;
              const end = Math.max(start, pinTrigger.end - 1);
              const target = Math.min(Math.max(gateRef.scrollTarget ?? start, start), end);
              gateRef.scrollTarget = target;
              lenis.scrollTo(target, { immediate: true, force: true });
            }, 160);
          };
          window.addEventListener('resize', onResize);
          disposers.push(() => {
            window.clearTimeout(resizeTimer);
            window.removeEventListener('resize', onResize);
          });

          const onKeyDown = (event: KeyboardEvent) => {
            if (!gateRef.isGateActive) return;
            const space = event.key === ' ' || event.key === 'Spacebar';
            if (space && event.shiftKey) {
              event.preventDefault();
              step(-1);
            } else if (event.key === 'ArrowDown' || event.key === 'PageDown' || (space && !event.shiftKey)) {
              event.preventDefault();
              step(1);
            } else if (event.key === 'ArrowUp' || event.key === 'PageUp') {
              event.preventDefault();
              step(-1);
            } else if (event.key === 'Home') {
              event.preventDefault();
              goToStep(0);
            } else if (event.key === 'End') {
              event.preventDefault();
              goToStep(2);
            }
            // Tab is left untouched: panel focus is the deliberate override.
          };
          window.addEventListener('keydown', onKeyDown);
          disposers.push(
            () => window.removeEventListener('keydown', onKeyDown),
            () => pinTrigger.kill(),
          );
        }

        panels.forEach((panel, index) => {
          const selectThis = () => goToStep(index);
          // Hover only counts before the gate engages; once pinned, click or
          // focus is the deliberate override.
          const hoverThis = () => {
            // Hover is the pre-pin affordance only: never while the gate is
            // locked, mid-transition, or while the page is still moving under
            // a resting cursor (scroll-in / scroll-out would change steps).
            if (gateRef.isGateActive || gateRef.isTransitioning) return;
            if (performance.now() - input.scroll < 180) return;
            goToStep(index);
          };
          panel.addEventListener('mouseenter', hoverThis);
          panel.addEventListener('focus', selectThis);
          panel.addEventListener('click', selectThis);
          disposers.push(() => {
            panel.removeEventListener('mouseenter', hoverThis);
            panel.removeEventListener('focus', selectThis);
            panel.removeEventListener('click', selectThis);
          });
        });

        gsap.from('.panel-in', {
          y: 120,
          opacity: 0,
          duration: 1.1,
          stagger: 0.12,
          ease: 'power3.out',
          scrollTrigger: { trigger: '#loop', start: 'top 60%' },
        });
        gsap.to('.loop-cloud', {
          x: 60,
          ease: 'none',
          scrollTrigger: { trigger: '#loop', start: 'top bottom', end: 'bottom top', scrub: true },
        });

        return () => {
          releaseGate();
          gsap.ticker.remove(gateTick);
          stepObserver?.kill();
          stepObserver = null;
          releaseLoopGate = null;
          disposers.forEach((off) => off());
        };
      });

      media.add('(max-width: 760px)', () => {
        gsap.utils.toArray<HTMLElement>('.panel').forEach((panel) => {
          gsap.from(Array.from(panel.children), {
            y: 28,
            opacity: 0,
            duration: 0.9,
            stagger: 0.1,
            ease: 'power3.out',
            clearProps: 'transform,opacity',
            scrollTrigger: { trigger: panel, start: 'top 85%' },
          });
        });
      });

      // ── CTA ──────────────────────────────────────────────────────────────
      gsap.fromTo(
        '#ctaImg',
        { yPercent: -12 },
        {
          yPercent: 0,
          ease: 'none',
          scrollTrigger: { trigger: '#cta', start: 'top bottom', end: 'bottom bottom', scrub: true },
        },
      );
      gsap.from('#ctaCard', {
        y: 80,
        scale: 0.94,
        opacity: 0,
        filter: 'blur(10px)',
        duration: 1.2,
        ease: 'power3.out',
        scrollTrigger: { trigger: '#cta', start: 'top 60%' },
      });

      // ── Footer emblem: dots bounce → merge → mark draws → ring draws ────
      const dots = gsap.utils.toArray<SVGCircleElement>('.fdot');
      if (dots.length === 3) {
        gsap
          .timeline({ scrollTrigger: { trigger: '#footer', start: 'top 92%' } })
          .to(dots, { y: -8, duration: 0.25, stagger: 0.08, yoyo: true, repeat: 3, ease: 'sine.inOut' })
          .to(dots, { attr: { cx: 24, cy: 52 }, duration: 0.45, ease: 'power3.inOut' })
          .to([dots[1], dots[2]], { opacity: 0, duration: 0.1 })
          .to('#fMarkA', { strokeDashoffset: 0, duration: 0.6, ease: 'power3.out' }, '-=.05')
          .to(dots[0], { opacity: 0, attr: { r: 5.5 }, duration: 0.3, ease: 'back.out(3)' }, '<')
          .to('#fMarkB', { strokeDashoffset: 0, duration: 0.5, ease: 'power3.out' }, '-=.2')
          .to('#fRing', { strokeDashoffset: 0, duration: 0.9, ease: 'power2.inOut' }, '-=.3');
      }

      ScrollTrigger.refresh();
    };

    const scrollToInitialHash = () => {
      if (initialHash.length < 2) return;
      jumpToHash(initialHash, true);
    };

    // ── Generated scenery + intro timeline ────────────────────────────────
    const ctx = gsap.context(() => {
      buildSqFields(root, reduceMotion);
      buildGlass(root);
      buildPetals(root);

      if (reduceMotion) {
        // Final state immediately; no intro, no scroll lock.
        root.removeAttribute('data-intro');
        gsap.set('.bloom-app', { clearProps: 'all' });
        root.querySelector('.backdrop')?.remove();
        setupScroll();
        scrollToInitialHash();
        return;
      }

      lenis.stop();

      const intro = gsap.timeline({ delay: 0.25 });
      intro
        // Keep the opening fit subtle and strictly ease-out. Animating page
        // layout or adding overshoot makes the hero look like it snaps to size.
        // Only GPU-composited `transform` changes; the final layout is unchanged.
        .fromTo(
          '.bloom-app',
          { scale: 0.98 },
          { scale: 1, duration: 1.4, ease: 'power3.out' },
        )
        .fromTo(
          ['.nav', '.github-pill'],
          { opacity: 0, y: -16 },
          { opacity: 1, y: 0, duration: 0.8, ease: 'power3.out' },
          '-=.5',
        )
        .fromTo(
          '#heroTitle .w',
          { opacity: 0, y: 24, filter: 'blur(10px)' },
          { opacity: 1, y: 0, filter: 'blur(0px)', duration: 1, stagger: 0.07, ease: 'power3.out' },
          '-=.7',
        )
        .fromTo(
          '.cloud-l',
          { x: -120, opacity: 0 },
          { x: 0, opacity: 1, duration: 1.6, ease: 'power3.out' },
          0.4,
        )
        .fromTo(
          '.cloud-r',
          { x: 120, opacity: 0 },
          { x: 0, opacity: 1, duration: 1.6, ease: 'power3.out' },
          0.4,
        )
        .fromTo(
          '#heroGlass .glass',
          { opacity: 0, scale: 0.96 },
          {
            opacity: 1,
            scale: 1,
            duration: 0.6,
            stagger: { each: 0.05, from: 'random' },
            ease: 'power3.out',
          },
          '-=1',
        );

      intro.eventCallback('onComplete', () => {
        root.removeAttribute('data-intro');
        gsap.set('.bloom-app', { clearProps: 'all' });
        root.querySelector('.backdrop')?.remove();
        lenis.start();
        scrollCtx = gsap.context(() => setupScroll(), root);
        if (pendingAnchor) {
          // Honour a nav click made while the intro was still running.
          const href = pendingAnchor;
          pendingAnchor = null;
          if (jumpToHash(href, false)) return;
        }
        scrollToInitialHash();
      });
    }, root);

    const onWindowLoad = () => ScrollTrigger.refresh();
    window.addEventListener('load', onWindowLoad);

    // Back/forward cache restores a frozen page; put it back at the top so the
    // hero is not cropped by a stale scroll offset.
    const onPageShow = (event: PageTransitionEvent) => {
      if (!event.persisted || initialHash) return;
      window.scrollTo(0, 0);
      ScrollTrigger.refresh();
    };
    window.addEventListener('pageshow', onPageShow);

    // ── Full teardown on any client navigation away from `/` ──────────────
    return () => {
      window.removeEventListener('load', onWindowLoad);
      window.removeEventListener('pageshow', onPageShow);
      window.clearTimeout(hashTimer);
      root.removeEventListener('click', onAnchorClick);
      if ('scrollRestoration' in history) {
        history.scrollRestoration = previousScrollRestoration;
      }
      // Release the #loop gate before anything is destroyed: no wheel
      // preventDefault or frozen Lenis instance may survive navigation.
      stepObserver?.kill();
      stepObserver = null;
      releaseLoopGate = null;
      lenis.start();
      media?.revert();
      scrollCtx?.revert();
      ctx.revert();
      lenis.destroy();
      gsap.ticker.remove(tick);
      gsap.ticker.lagSmoothing(0);
      ScrollTrigger.getAll().forEach((trigger) => trigger.kill());
      document.body.classList.remove('bloom-page');
    };
  }, []);

  return (
    <div className="bloom" data-intro="true" ref={rootRef}>
      <div className="backdrop" aria-hidden="true" />

      <div className="bloom-app">
        <BloomHero />
        <BloomStats />
        <BloomPreview />
        <BloomModels />
        <BloomLoop />
        <BloomSetup />
        <BloomDesktop />
        <BloomCta />
        <BloomFooter />
      </div>
    </div>
  );
}
