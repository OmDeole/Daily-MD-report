import express from 'express';
import fs from 'fs';
import path from 'path';
import multer from 'multer';
import { createServer as createViteServer } from 'vite';
import {
  INPUT_DIR,
  MANPOWER_DIR,
  OUTPUT_CRM_XLSX,
  ensureDefaultInputFolderFiles,
  getDeviationsFromDb,
  saveDeviationToDb,
  deleteDeviationFromDb,
  saveCalloutToDb,
  deleteCalloutFromDb,
  saveManpowerActionToDb,
} from './server/db.ts';
import { buildStrictData, generateCrmRolloverWorkbook } from './server/engine.ts';

try {
  ensureDefaultInputFolderFiles();
  generateCrmRolloverWorkbook('2026-12-05');
} catch (err) {
  console.error('[Startup] Warning during Input folder initialization:', err);
}

const upload = multer({
  storage: multer.diskStorage({
    destination: (req, _file, cb) => {
      const targetSubfolder = String(req.body?.subfolder || '').trim();
      const allowedSubfolders = ['MF1', 'MF2', 'MF3', 'Machining'];
      if (targetSubfolder && allowedSubfolders.includes(targetSubfolder)) {
        const subDir = path.join(MANPOWER_DIR, targetSubfolder);
        if (!fs.existsSync(subDir)) fs.mkdirSync(subDir, { recursive: true });
        cb(null, subDir);
      } else if (targetSubfolder === 'Manpower Data') {
        cb(null, MANPOWER_DIR);
      } else {
        cb(null, INPUT_DIR);
      }
    },
    filename: (_req, file, cb) => {
      const safeName = path.basename(file.originalname).replace(/[^a-zA-Z0-9._\-\s]/g, '');
      cb(null, safeName || 'uploaded_file.xlsx');
    },
  }),
  limits: {
    fileSize: 25 * 1024 * 1024,
  },
});

async function startServer() {
  const app = express();
  const PORT = 3000;

  app.use(express.json({ limit: '5mb' }));

  // 1. Unified Dashboard Payload from /Input folder + SQLite DB
  app.get('/api/data', (_req, res) => {
    try {
      const payload = buildStrictData();
      res.json(payload);
    } catch (e: any) {
      console.error('[API /api/data] Error:', e);
      res.status(500).json({ error: e?.message || 'Failed to build strict data payload' });
    }
  });

  // 2. 4M Deviation & Escalation Register CRUD (Persisted to SQLite DB + Executive_4M_Deviation_Log.xlsx)
  app.post('/api/save_4m', (req, res) => {
    try {
      const result = saveDeviationToDb(req.body || {});
      if (!result.ok) {
        res.status(400).json(result);
        return;
      }
      res.json({ ...result, deviations: getDeviationsFromDb() });
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Error saving 4M entry' });
    }
  });

  app.post('/api/delete_4m', (req, res) => {
    try {
      const entryId = String(req.body?.Entry_ID || '').trim();
      const result = deleteDeviationFromDb(entryId);
      res.json({ ...result, deviations: getDeviationsFromDb() });
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Error deleting 4M entry' });
    }
  });

  // 3. Dashboard Callout Notes CRUD (Persisted in SQLite DB)
  app.post('/api/save_callout', (req, res) => {
    try {
      const result = saveCalloutToDb(req.body || {});
      res.json(result);
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Error saving callout' });
    }
  });

  app.post('/api/delete_callout', (req, res) => {
    try {
      const id = String(req.body?.id || '').trim();
      const result = deleteCalloutFromDb(id);
      res.json(result);
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Error deleting callout' });
    }
  });

  // 4. Manpower Chronic Absenteeism HR / Supervisor Action CRUD (Persisted in SQLite DB)
  app.post('/api/save_manpower_action', (req, res) => {
    try {
      const result = saveManpowerActionToDb(req.body || {});
      res.json(result);
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Error saving manpower action' });
    }
  });

  // 5. Run CRM Weekly Rollover Engine & Download CRM_Weekly_Rollover_Plan.xlsx
  app.post('/api/crm/run_rollover', (req, res) => {
    try {
      const refDate = String(req.body?.ref_date || '2026-12-05').trim();
      const resRollover = generateCrmRolloverWorkbook(refDate);
      const payload = buildStrictData();
      res.json({ ok: true, rollover: resRollover, payload });
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Failed to run CRM rollover engine' });
    }
  });

  app.get('/api/crm/download_xlsx', (_req, res) => {
    try {
      if (!fs.existsSync(OUTPUT_CRM_XLSX)) {
        generateCrmRolloverWorkbook('2026-12-05');
      }
      res.download(OUTPUT_CRM_XLSX, 'CRM_Weekly_Rollover_Plan.xlsx');
    } catch (e: any) {
      res.status(500).json({ error: e?.message || 'Failed to download workbook' });
    }
  });

  // 6. Unified /Input Folder Management API (List files, Upload new Excel files, Download files)
  app.get('/api/input_files', (_req, res) => {
    try {
      const list: Array<{ name: string; relPath: string; size: number; updatedAt: string; modified: string; category: string }> = [];
      function scanDir(dir: string, prefix = '') {
        if (!fs.existsSync(dir)) return;
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const full = path.join(dir, entry.name);
          const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
          if (entry.isDirectory()) {
            scanDir(full, rel);
          } else if (!entry.name.startsWith('~$')) {
            const stat = fs.statSync(full);
            const iso = stat.mtime.toISOString();
            list.push({
              name: entry.name,
              relPath: rel,
              size: stat.size,
              updatedAt: iso,
              modified: iso,
              category: prefix || 'Root Input Folder',
            });
          }
        }
      }
      scanDir(INPUT_DIR);
      res.json({ folder: INPUT_DIR, files: list });
    } catch (e: any) {
      res.status(500).json({ error: e?.message || 'Failed to list Input folder' });
    }
  });

  app.post('/api/upload_input_files', upload.array('files', 20), (_req, res) => {
    try {
      generateCrmRolloverWorkbook('2026-12-05');
      const payload = buildStrictData();
      res.json({ ok: true, payload });
    } catch (e: any) {
      res.status(500).json({ ok: false, error: e?.message || 'Failed to process uploaded input files' });
    }
  });

  app.get('/api/download_input_file', (req, res) => {
    try {
      const rel = String(req.query.path || req.query.name || '').trim();
      if (!rel) {
        res.status(400).send('Missing path query');
        return;
      }
      const resolvedPath = path.resolve(INPUT_DIR, rel);
      if (!resolvedPath.startsWith(INPUT_DIR + path.sep)) {
        res.status(403).send('Access denied');
        return;
      }
      if (!fs.existsSync(resolvedPath)) {
        res.status(404).send('File not found');
        return;
      }
      res.download(resolvedPath, path.basename(resolvedPath));
    } catch (e: any) {
      res.status(500).send(e?.message || 'Error downloading file');
    }
  });

  if (process.env.NODE_ENV !== 'production') {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distPath = path.join(process.cwd(), 'dist');
    app.use(express.static(distPath));
    app.get('*all', (_req, res) => {
      res.sendFile(path.join(distPath, 'index.html'));
    });
  }

  app.listen(PORT, '0.0.0.0', () => {
    console.log(`[SERVER] Executive Production Summary II & RMPM running on http://localhost:${PORT}`);
    console.log(`[INPUT FOLDER] Unified data folder: ${INPUT_DIR}`);
  });
}

startServer();
