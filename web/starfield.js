// A quiet, slowly twinkling starfield behind the whole app (dark theme only).
// Pure decoration: it never takes clicks, and it stays still for people who
// have asked their system for reduced motion.
(() => {
  const canvas = document.getElementById("starfield");
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext("2d");
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let stars = [];
  let width = 0;
  let height = 0;
  let ratio = 1;

  function build() {
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * ratio);
    canvas.height = Math.floor(height * ratio);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    // Density follows screen area, with a cap so big monitors stay cheap.
    const count = Math.min(520, Math.round((width * height) / 3600));
    stars = Array.from({ length: count }, () => ({
      x: Math.random() * width,
      y: Math.random() * height,
      size: Math.random() < 0.15 ? 2 + Math.random() * 1.2 : 0.9 + Math.random() * 1.1,
      base: 0.45 + Math.random() * 0.55,
      speed: 0.4 + Math.random() * 1.4,
      phase: Math.random() * Math.PI * 2,
      drift: 0,
      warm: Math.random() < 0.18,
    }));
    // Bigger stars are "closer" and move faster, which gives depth.
    stars.forEach((star) => { star.drift = 0.12 + star.size * 0.14 + Math.random() * 0.1; });
  }

  function draw(time) {
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const t = time / 1000;
    for (const star of stars) {
      const twinkle = reduceMotion ? 1 : 0.55 + 0.45 * Math.sin(t * star.speed + star.phase);
      ctx.globalAlpha = Math.max(0.05, star.base * twinkle);
      ctx.fillStyle = star.warm ? "#ffe9c4" : "#dbe6ff";
      if (star.size > 2) {
        ctx.globalAlpha *= 0.22;
        ctx.beginPath();
        ctx.arc(star.x + star.size / 2, star.y + star.size / 2, star.size * 1.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = Math.min(1, ctx.globalAlpha * 4);
        ctx.beginPath();
        ctx.arc(star.x + star.size / 2, star.y + star.size / 2, star.size / 2, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.fillRect(star.x, star.y, star.size, star.size);
      }
      if (!reduceMotion) {
        star.y -= star.drift;
        if (star.y < -2) {
          star.y = height + 2;
          star.x = Math.random() * width;
        }
      }
    }
    drawShootingStar(t);
    ctx.globalAlpha = 1;
  }

  // Shooting stars: one big streak about every 5 seconds.
  const shooters = [];
  let nextShot = 2;
  function launch(t) {
    const fromLeft = Math.random() < 0.7;
    const speed = 900 + Math.random() * 400;
    const angle = (18 + Math.random() * 24) * Math.PI / 180;
    shooters.push({
      x: fromLeft ? Math.random() * width * 0.6 : width * (0.5 + Math.random() * 0.5),
      y: Math.random() * height * 0.55,
      vx: (fromLeft ? 1 : -1) * Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed,
      born: t,
      life: 1.3 + Math.random() * 0.5,
    });
  }

  function drawShootingStar(t) {
    if (reduceMotion) return;
    if (t > nextShot && shooters.length < 2) {
      launch(t);
      nextShot = t + 4.6 + Math.random() * 0.8;
    }
    for (let i = shooters.length - 1; i >= 0; i -= 1) {
      const s = shooters[i];
      const age = t - s.born;
      if (age > s.life) {
        shooters.splice(i, 1);
        continue;
      }
      const x = s.x + s.vx * age;
      const y = s.y + s.vy * age;
      const fade = Math.sin(Math.PI * (age / s.life));       // fades in and out
      const tailX = x - s.vx * 0.4;
      const tailY = y - s.vy * 0.4;
      const gradient = ctx.createLinearGradient(x, y, tailX, tailY);
      gradient.addColorStop(0, `rgba(255, 255, 255, ${fade})`);
      gradient.addColorStop(1, "rgba(160, 190, 255, 0)");
      ctx.globalAlpha = 1;
      ctx.strokeStyle = gradient;
      ctx.lineWidth = 3.5;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(tailX, tailY);
      ctx.stroke();
      // Bright head with a soft halo.
      ctx.fillStyle = `rgba(170, 200, 255, ${0.25 * fade})`;
      ctx.beginPath();
      ctx.arc(x, y, 9, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = `rgba(255, 255, 255, ${fade})`;
      ctx.beginPath();
      ctx.arc(x, y, 3.4, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function frame(time) {
    draw(time);
    if (!reduceMotion) requestAnimationFrame(frame);
  }

  build();
  window.addEventListener("resize", () => {
    build();
    if (reduceMotion) draw(0);
  });
  requestAnimationFrame(frame);
})();
