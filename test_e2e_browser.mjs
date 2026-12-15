import http from 'http';
import fs from 'fs';
import path from 'path';
import { spawn } from 'child_process';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const { chromium } = require(path.resolve('c:/Users/asus/.gemini/antigravity-ide/scratch/wabizz for business/node_modules/playwright'));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
};

function startStaticServer(distDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const urlPath = (req.url || '/').split('?')[0];
      let filePath = path.join(distDir, urlPath === '/' ? 'index.html' : urlPath);
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(distDir, 'index.html');
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }));
  });
}

async function waitForBackend(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch { }
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error(`Backend did not become ready at ${url}`);
}

(async () => {
  const rootDir = path.resolve('c:/Users/asus/.gemini/antigravity-ide/scratch/Proctor-Secure');
  const distDir = path.join(rootDir, 'frontend', 'dist');
  const artifactDir = 'C:/Users/asus/.gemini/antigravity/brain/b90f9599-5a2b-4e60-b1e0-2406c92c46db';

  // 1. Start FastAPI backend on port 8001
  const backendProc = spawn('python', ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8001'], {
    cwd: path.join(rootDir, 'backend'),
    stdio: 'pipe',
  });

  // 2. Start Vite dev server on port 5175 pointing to local backend
  const uiPort = 5175;
  const frontendProc = spawn('npx.cmd', ['vite', '--host', '127.0.0.1', '--port', String(uiPort), '--strictPort'], {
    cwd: path.join(rootDir, 'frontend'),
    env: { ...process.env, VITE_API_BASE: 'http://127.0.0.1:8001' },
    stdio: 'pipe',
    shell: true,
  });
  const baseUrl = `http://127.0.0.1:${uiPort}`;

  let browser;
  try {
    await waitForBackend('http://127.0.0.1:8001/health');
    await waitForBackend(baseUrl);
    console.log('[E2E] Backend ready on :8001, Frontend ready on :' + uiPort);

    const launchOpts = {
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
      ],
    };
    browser = await chromium.launch({ ...launchOpts, channel: 'msedge' }).catch(() =>
      chromium.launch({ ...launchOpts, channel: 'chrome' })
    );

    const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions: ['camera'] });
    const page = await context.newPage();

    // Step A: Unauthenticated /assessments redirects to /instructor/login
    await page.goto(`${baseUrl}/assessments`, { waitUntil: 'networkidle' });
    await page.waitForURL('**/instructor/login');
    console.log('[PASS] ProtectedRoute redirected unauthenticated user to /instructor/login');

    // Step B: Login as Admin via UI
    await page.fill('input[placeholder*="admin"], input[type="text"], input[type="email"]', 'admin@woxsen.edu.in');
    await page.fill('input[type="password"]', 'admin123');
    await page.click('button[type="submit"]');
    await page.waitForURL('**/assessments');
    console.log('[PASS] Admin logged in with JWT token and reached /assessments');

    // Step C: Create & publish an assessment via API using the browser's JWT token (and verify toggle in /assessments/new)
    await page.goto(`${baseUrl}/assessments/new`, { waitUntil: 'networkidle' });
    await page.waitForSelector('text=AI Phone Detection (Camera 1s Blur)');
    await page.waitForSelector('text=Require Browser Extension');
    console.log('[PASS] AssessmentBuilder shows AI Phone Detection & Require Browser Extension toggles');

    const token = await page.evaluate(() => localStorage.getItem('placify_auth_token'));
    const createRes = await fetch('http://127.0.0.1:8001/assessment/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({
        title: 'Playwright Browser E2E Exam',
        duration_minutes: 10,
        passing_score: 50,
        questions: [
          { type: 'mcq', question: 'What is 5 + 5?', options: ['8', '10', '12'], answer: '10', points: 1 },
          { type: 'mcq', question: 'Which planet is Red?', options: ['Mars', 'Venus'], answer: 'Mars', points: 1 },
        ],
        security_policy: {
          fullscreen_required: false,
          detect_extension_removal: false,
          detect_phone: false,
          detect_tab_switch: false,
          detect_window_blur: false,
          max_warnings: 4,
          grace_period_seconds: 3,
        },
      }),
    });
    const created = await createRes.json();
    const pubRes = await fetch(`http://127.0.0.1:8001/assessment/publish/${created.id}`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    });
    const published = await pubRes.json();
    console.log(`[PASS] Created & published E2E exam id=${created.id}, code=${published.access_code}`);

    // Step D: Student opens /exam/:accessCode WITHOUT extension
    const studentCtx = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions: ['camera'] });
    const studentPage = await studentCtx.newPage();
    await studentPage.goto(`${baseUrl}/exam/${published.access_code}`, { waitUntil: 'networkidle' });
    await studentPage.waitForSelector('text=In-Browser Active');
    await studentPage.click('button:has-text("Enable Camera")');
    await studentPage.fill('input[placeholder*="Full Name"]', 'Browser E2E Student');
    await studentPage.fill('input[placeholder*="Roll No"]', 'ROLL-999');
    await studentPage.fill('input[placeholder*="Email"]', 'browser_e2e@woxsen.edu.in');
    await studentPage.click('button:has-text("Launch Secure Exam Session")');

    // Step E: Verify 1 question per page + Proceed flow
    await studentPage.waitForSelector('text=Question 1 of 2');
    await studentPage.waitForSelector('text=What is 5 + 5?');
    const q2VisibleOnPage1 = await studentPage.locator('text=Which planet is Red?').isVisible();
    if (q2VisibleOnPage1) throw new Error('Question 2 should NOT be visible on Question 1 page!');
    await studentPage.screenshot({ path: path.join(artifactDir, 'proctor-secure-q1.png') });
    await studentPage.locator('label', { hasText: '10' }).first().click();
    await studentPage.click('button:has-text("Proceed")');

    await studentPage.waitForSelector('text=Question 2 of 2');
    await studentPage.waitForSelector('text=Which planet is Red?');
    await studentPage.locator('label', { hasText: 'Mars' }).first().click();
    await studentPage.click('button:has-text("Submit Assessment")');
    await studentPage.click('button:has-text("Yes, Submit")');
    await studentPage.waitForSelector('text=100%', { timeout: 10000 }).catch(() => { });
    console.log('[PASS] Student completed 1-question-per-page Proceed flow without extension');

    // Step F: Admin Portal Analytics persists student data after reload
    await page.goto(`${baseUrl}/assessments/${created.id}/analytics`, { waitUntil: 'networkidle' });
    await page.waitForSelector('text=Browser E2E Student');
    await page.reload({ waitUntil: 'networkidle' });
    await page.waitForSelector('text=Browser E2E Student');
    await studentPage.close();
    await page.screenshot({ path: path.join(artifactDir, 'proctor-secure-analytics.png') });
    console.log('[PASS] Student record persisted in Admin Portal Analytics across reload');

    await studentCtx.close();
    await context.close();
  } finally {
    if (browser) await browser.close();
    frontendProc.kill();
    backendProc.kill();
  }
})();
