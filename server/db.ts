import fs from 'fs';
import path from 'path';
import Database from 'better-sqlite3';
import * as XLSXNamespace from 'xlsx';
const XLSX: typeof XLSXNamespace = (XLSXNamespace as any).default || XLSXNamespace;

export const INPUT_DIR = path.resolve(process.cwd(), 'Input');
export const MANPOWER_DIR = path.join(INPUT_DIR, 'Manpower Data');
export const DB_PATH = path.join(INPUT_DIR, 'executive_mis.db');
export const DEVIATION_XLSX = path.join(INPUT_DIR, 'Executive_4M_Deviation_Log.xlsx');
export const OUTPUT_CRM_XLSX = path.join(INPUT_DIR, 'CRM_Weekly_Rollover_Plan.xlsx');

if (!fs.existsSync(INPUT_DIR)) {
  fs.mkdirSync(INPUT_DIR, { recursive: true });
}
if (!fs.existsSync(MANPOWER_DIR)) {
  fs.mkdirSync(MANPOWER_DIR, { recursive: true });
}

export const db = new Database(DB_PATH);
db.pragma('journal_mode = WAL');

db.exec(`
  CREATE TABLE IF NOT EXISTS deviations (
    Entry_ID TEXT PRIMARY KEY,
    Key TEXT NOT NULL,
    Level TEXT NOT NULL,
    Mini_Factory TEXT NOT NULL,
    Product_Number TEXT NOT NULL,
    Product_Name TEXT NOT NULL,
    Category_4M TEXT NOT NULL,
    Issues TEXT NOT NULL,
    Action_Taken TEXT NOT NULL,
    Responsible TEXT NOT NULL,
    Target_Date TEXT NOT NULL,
    Recoverable TEXT NOT NULL,
    Escalation TEXT NOT NULL,
    Status TEXT NOT NULL,
    Updated_At TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS callouts (
    id TEXT PRIMARY KEY,
    section TEXT NOT NULL,
    mf TEXT NOT NULL,
    line TEXT NOT NULL,
    date TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS manpower_actions (
    emp_uid TEXT PRIMARY KEY,
    unit TEXT NOT NULL,
    emp_no TEXT NOT NULL,
    hr_status TEXT NOT NULL,
    supervisor_action TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );
`);

export const DEVIATION_COLS = [
  'Entry_ID',
  'Key',
  'Level',
  'Mini Factory',
  'Product Number',
  'Product Name',
  '4M Category',
  'Issues',
  'Action Taken',
  'Responsible',
  'Target Date',
  'Recoverable',
  'Escalation',
  'Status',
  'Updated At',
];

export function syncDeviationsFromExcelToDb() {
  const countRow = db.prepare('SELECT COUNT(*) as cnt FROM deviations').get() as { cnt: number };
  if (countRow.cnt === 0 && fs.existsSync(DEVIATION_XLSX)) {
    try {
      const wb = XLSX.readFile(DEVIATION_XLSX);
      const sheetName = wb.SheetNames[0];
      if (sheetName) {
        const rows = XLSX.utils.sheet_to_json<Record<string, any>>(wb.Sheets[sheetName], { defval: '' });
        const insertStmt = db.prepare(`
          INSERT OR REPLACE INTO deviations (
            Entry_ID, Key, Level, Mini_Factory, Product_Number, Product_Name,
            Category_4M, Issues, Action_Taken, Responsible, Target_Date,
            Recoverable, Escalation, Status, Updated_At
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        `);
        rows.forEach((r, idx) => {
          const entryId = String(r['Entry_ID'] || r['Key'] || `LEGACY_${idx}`).trim();
          const mf = String(r['Mini Factory'] || '').trim();
          const key = String(r['Key'] || (mf ? `MF::${mf}::ALL` : '')).trim();
          if (!key && !mf) return;
          insertStmt.run(
            entryId,
            key,
            String(r['Level'] || 'PART').trim(),
            mf,
            String(r['Product Number'] || 'ALL').trim(),
            String(r['Product Name'] || '').trim(),
            String(r['4M Category'] || 'Machine').trim(),
            String(r['Issues'] || '').trim(),
            String(r['Action Taken'] || '').trim(),
            String(r['Responsible'] || '').trim(),
            String(r['Target Date'] || '').trim(),
            String(r['Recoverable'] || 'Yes').trim(),
            String(r['Escalation'] || 'None').trim(),
            String(r['Status'] || 'Open').trim(),
            String(r['Updated At'] || new Date().toISOString().slice(0, 16).replace('T', ' ')).trim()
          );
        });
      }
    } catch (e) {
      console.warn('[DB] Could not import existing Executive_4M_Deviation_Log.xlsx:', e);
    }
  }
}

export function exportDeviationsDbToExcel() {
  try {
    const rows = getDeviationsFromDb();
    const ws = XLSX.utils.json_to_sheet(rows, { header: DEVIATION_COLS });
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, '4M_Deviations');
    XLSX.writeFile(wb, DEVIATION_XLSX);
  } catch (e) {
    console.warn('[DB] Could not write Executive_4M_Deviation_Log.xlsx:', e);
  }
}

export function getDeviationsFromDb(): Record<string, string>[] {
  const rows = db.prepare('SELECT * FROM deviations ORDER BY Updated_At DESC').all() as any[];
  return rows.map((r) => ({
    'Entry_ID': r.Entry_ID,
    'Key': r.Key,
    'Level': r.Level,
    'Mini Factory': r.Mini_Factory,
    'Product Number': r.Product_Number,
    'Product Name': r.Product_Name,
    '4M Category': r.Category_4M,
    'Issues': r.Issues,
    'Action Taken': r.Action_Taken,
    'Responsible': r.Responsible,
    'Target Date': r.Target_Date,
    'Recoverable': r.Recoverable,
    'Escalation': r.Escalation,
    'Status': r.Status,
    'Updated At': r.Updated_At,
  }));
}

export function saveDeviationToDb(entry: Record<string, any>) {
  const key = String(entry['Key'] || '').trim();
  if (!key) {
    return { ok: false, error: 'Missing record Key' };
  }
  const entryId = String(entry['Entry_ID'] || '').trim() || `DEV_${Date.now()}`;
  const nowStr = new Date().toISOString().slice(0, 16).replace('T', ' ');
  const rec = {
    'Entry_ID': entryId,
    'Key': key,
    'Level': String(entry['Level'] || 'PART').trim(),
    'Mini Factory': String(entry['Mini Factory'] || '').trim(),
    'Product Number': String(entry['Product Number'] || '').trim(),
    'Product Name': String(entry['Product Name'] || '').trim(),
    '4M Category': String(entry['4M Category'] || 'Machine').trim(),
    'Issues': String(entry['Issues'] || '').trim(),
    'Action Taken': String(entry['Action Taken'] || '').trim(),
    'Responsible': String(entry['Responsible'] || '').trim(),
    'Target Date': String(entry['Target Date'] || '').trim(),
    'Recoverable': String(entry['Recoverable'] || 'Yes').trim(),
    'Escalation': String(entry['Escalation'] || 'None').trim(),
    'Status': String(entry['Status'] || 'Open').trim(),
    'Updated At': nowStr,
  };

  db.prepare(`
    INSERT OR REPLACE INTO deviations (
      Entry_ID, Key, Level, Mini_Factory, Product_Number, Product_Name,
      Category_4M, Issues, Action_Taken, Responsible, Target_Date,
      Recoverable, Escalation, Status, Updated_At
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  `).run(
    rec['Entry_ID'],
    rec['Key'],
    rec['Level'],
    rec['Mini Factory'],
    rec['Product Number'],
    rec['Product Name'],
    rec['4M Category'],
    rec['Issues'],
    rec['Action Taken'],
    rec['Responsible'],
    rec['Target Date'],
    rec['Recoverable'],
    rec['Escalation'],
    rec['Status'],
    rec['Updated At']
  );

  exportDeviationsDbToExcel();
  return { ok: true, record: rec };
}

export function deleteDeviationFromDb(entryId: string) {
  db.prepare('DELETE FROM deviations WHERE Entry_ID = ?').run(String(entryId || '').trim());
  exportDeviationsDbToExcel();
  return { ok: true };
}

export function getCalloutsFromDb() {
  return db.prepare('SELECT * FROM callouts ORDER BY created_at DESC').all() as Array<{
    id: string;
    section: string;
    mf: string;
    line: string;
    date: string;
    text: string;
    created_at: string;
  }>;
}

export function saveCalloutToDb(payload: {
  id?: string;
  section: string;
  mf: string;
  line: string;
  date: string;
  text: string;
}) {
  const id = String(payload.id || `CO_${Date.now()}`).trim();
  const nowStr = new Date().toISOString();
  db.prepare(`
    INSERT OR REPLACE INTO callouts (id, section, mf, line, date, text, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?)
  `).run(
    id,
    String(payload.section || 'chart-deu-plant').trim(),
    String(payload.mf || 'ALL').trim(),
    String(payload.line || 'ALL').trim(),
    String(payload.date || '').trim(),
    String(payload.text || '').trim(),
    nowStr
  );
  return { ok: true, id };
}

export function deleteCalloutFromDb(id: string) {
  db.prepare('DELETE FROM callouts WHERE id = ?').run(String(id || '').trim());
  return { ok: true };
}

export function getManpowerActionsMap(): Record<string, { hr_status: string; supervisor_action: string }> {
  const rows = db.prepare('SELECT * FROM manpower_actions').all() as any[];
  const map: Record<string, { hr_status: string; supervisor_action: string }> = {};
  rows.forEach((r) => {
    map[r.emp_uid] = {
      hr_status: r.hr_status || '',
      supervisor_action: r.supervisor_action || '',
    };
  });
  return map;
}

export function saveManpowerActionToDb(payload: {
  emp_uid?: string;
  emp_key?: string;
  unit?: string;
  emp_no?: string;
  hr_status?: string;
  supervisor_action?: string;
}) {
  const uid = String(payload.emp_uid || payload.emp_key || '').trim();
  if (!uid) return { ok: false };
  const existing = db.prepare('SELECT * FROM manpower_actions WHERE emp_uid = ?').get(uid) as any;
  const hrStatus = payload.hr_status !== undefined ? String(payload.hr_status) : (existing?.hr_status || '');
  const supAction = payload.supervisor_action !== undefined ? String(payload.supervisor_action) : (existing?.supervisor_action || '');
  const unit = String(payload.unit || existing?.unit || uid.split('::')[0] || 'MF1');
  const empNo = String(payload.emp_no || existing?.emp_no || uid.split('::')[1] || '');
  db.prepare(`
    INSERT OR REPLACE INTO manpower_actions (emp_uid, unit, emp_no, hr_status, supervisor_action, updated_at)
    VALUES (?, ?, ?, ?, ?, ?)
  `).run(uid, unit, empNo, hrStatus, supAction, new Date().toISOString());
  return { ok: true };
}

// ============================================================================
// SEED REALISTIC DECEMBER 2026 EXCEL WORKBOOKS IN /Input IF NOT PRESENT
// ============================================================================
export function ensureDefaultInputFolderFiles() {
  // 1. Calendar.xlsx (Dec 2026: 2026-12-01 to 2026-12-31)
  const calPath = path.join(INPUT_DIR, 'Calendar.xlsx');
  if (!fs.existsSync(calPath)) {
    const calRows: any[] = [];
    for (let d = 1; d <= 31; d++) {
      const dt = new Date(Date.UTC(2026, 11, d));
      const iso = dt.toISOString().slice(0, 10);
      const isSun = dt.getUTCDay() === 0;
      const isWork = isSun ? 0 : 1;
      const wkNo = Math.floor((d - 1) / 7) + 1;
      calRows.push({
        'Date': iso,
        'Is_Working': isWork,
        'Week no': `WK0${wkNo}`,
      });
    }
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(calRows), 'Calendar');
    XLSX.writeFile(wb, calPath);
  }

  // Catalog of parts across MF1, MF2, MF3, Machining
  const catalog = [
    { part: '70010451', desc: 'CWA 400 Electrical Water Pump', mf: 'MF1', line: 'CWA Assembly Line 1', price: 3450, mPlan: 12500, wPlans: [2500, 3000, 3000, 2500, 1500] },
    { part: '70010452', desc: 'CWA 200 Compact Coolant Pump', mf: 'MF1', line: 'CWA Assembly Line 2', price: 2890, mPlan: 15000, wPlans: [3000, 3600, 3600, 3000, 1800] },
    { part: '70020810', desc: 'Electronic Throttle Body ETB-45', mf: 'MF1', line: 'ETB Line 1', price: 1920, mPlan: 18000, wPlans: [3600, 4200, 4200, 3600, 2400] },
    { part: '70030511', desc: 'EGR Valve Assembly Gen-3', mf: 'MF2', line: 'EGR Line 1', price: 4120, mPlan: 10000, wPlans: [2000, 2400, 2400, 2000, 1200] },
    { part: '70030519', desc: 'EGR Cooler Module Heavy Duty', mf: 'MF2', line: 'EGR Line 2', price: 5250, mPlan: 7500, wPlans: [1500, 1800, 1800, 1500, 900] },
    { part: '70040901', desc: 'Exhaust Flap Valve EFV-60', mf: 'MF2', line: 'Flap Line 1', price: 2150, mPlan: 13000, wPlans: [2600, 3100, 3100, 2600, 1600] },
    { part: '70050101', desc: 'Solenoid Diverter Valve SDV-12', mf: 'MF3', line: 'Solenoid Line 1', price: 1180, mPlan: 22500, wPlans: [4500, 5400, 5400, 4500, 2700] },
    { part: '70050108', desc: 'Proportional Oil Control Valve OCV', mf: 'MF3', line: 'Solenoid Line 2', price: 1450, mPlan: 20000, wPlans: [4000, 4800, 4800, 4000, 2400] },
    { part: '70060220', desc: 'Vacuum Pump Mechanical VP-85', mf: 'MF3', line: 'Vacuum Pump Line', price: 2740, mPlan: 11250, wPlans: [2250, 2700, 2700, 2250, 1350] },
    { part: '80090111', desc: 'Machined Aluminium Housing CWA', mf: 'Machining', line: 'CNC Machining Line 1', price: 650, mPlan: 25000, wPlans: [5000, 6000, 6000, 5000, 3000] },
    { part: '80090115', desc: 'Precision Machined Rotor Shaft', mf: 'Machining', line: 'CNC Machining Line 2', price: 420, mPlan: 27500, wPlans: [5500, 6600, 6600, 5500, 3300] },
  ];

  // 2. Price.xlsx
  const pricePath = path.join(INPUT_DIR, 'Price.xlsx');
  if (!fs.existsSync(pricePath)) {
    const priceRows = catalog.map((c) => ({
      'Part #': c.part,
      'Product name': c.desc,
      'Sales price / Unit': c.price,
    }));
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(priceRows), 'Price');
    XLSX.writeFile(wb, pricePath);
  }

  // 3. Master.xlsx
  const masterPath = path.join(INPUT_DIR, 'Master.xlsx');
  if (!fs.existsSync(masterPath)) {
    const masterRows = catalog.map((c) => ({
      'Part #': c.part,
      'Description': c.desc,
      'Line': c.line,
      'Minifactory': c.mf,
    }));
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(masterRows), 'Master');
    XLSX.writeFile(wb, masterPath);
  }

  // 4. Exchange Rate.xlsx
  const exchPath = path.join(INPUT_DIR, 'Exchange Rate.xlsx');
  if (!fs.existsSync(exchPath)) {
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(
      wb,
      XLSX.utils.json_to_sheet([
        { Currency: 'EUR', Rate_INR: 91.5 },
        { Currency: 'USD', Rate_INR: 84.2 },
      ]),
      'Exchange_Rate'
    );
    XLSX.writeFile(wb, exchPath);
  }

  // 5. Demand.xlsx
  const demandPath = path.join(INPUT_DIR, 'Demand.xlsx');
  if (!fs.existsSync(demandPath)) {
    const demandRows = catalog.map((c) => ({
      'Part #': c.part,
      'Products': c.desc,
      'Mini Factory': c.mf,
      'Dec Production plan': c.mPlan,
      'Target 100%': c.mPlan,
    }));
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(demandRows), 'Demand');
    XLSX.writeFile(wb, demandPath);
  }

  // 6. Production Plan.xlsx (Sheets: MF1, MF2, MF3, Machining for Dec 2026)
  const prodPlanPath = path.join(INPUT_DIR, 'Production Plan.xlsx');
  if (!fs.existsSync(prodPlanPath)) {
    const wb = XLSX.utils.book_new();
    const mfs = ['MF1', 'MF2', 'MF3', 'Machining'];
    for (const mfName of mfs) {
      const mfItems = catalog.filter((c) => c.mf === mfName);
      const sheetRows: any[] = [];
      for (let d = 1; d <= 31; d++) {
        const dt = new Date(Date.UTC(2026, 11, d));
        const isSun = dt.getUTCDay() === 0;
        const iso = dt.toISOString().slice(0, 10);
        for (const item of mfItems) {
          const dailyTarget = isSun ? 0 : Math.round(item.mPlan / 27);
          const sA = Math.round(dailyTarget * 0.38);
          const sB = Math.round(dailyTarget * 0.35);
          const sC = Math.max(0, dailyTarget - sA - sB);
          sheetRows.push({
            'Date': iso,
            'Mini Factory': mfName,
            'Line': item.line,
            'Product Number': item.part,
            'Product Name': item.desc,
            'A': sA,
            'B': sB,
            'C': sC,
            'Total': dailyTarget,
          });
        }
      }
      XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(sheetRows), mfName);
    }
    XLSX.writeFile(wb, prodPlanPath);
  }

  // 7. CRM.xlsx (With 'Part no.', 'Description', 'Prodn/ shift' having 'Plan', 'Act', 'CB' rows and WK01..WK05)
  const crmPath = path.join(INPUT_DIR, 'CRM.xlsx');
  if (!fs.existsSync(crmPath)) {
    const wb = XLSX.utils.book_new();
    const lines = Array.from(new Set(catalog.map((c) => c.line)));
    for (const ln of lines) {
      const items = catalog.filter((c) => c.line === ln);
      const aoa: any[][] = [
        ['Part no.', 'Description', 'Prodn/ shift', 'WK01', 'WK02', 'WK03', 'WK04', 'WK05'],
      ];
      for (const it of items) {
        aoa.push([it.part, it.desc, 'Plan', it.wPlans[0], it.wPlans[1], it.wPlans[2], it.wPlans[3], it.wPlans[4]]);
        aoa.push(['', '', 'Act', Math.round(it.wPlans[0] * 0.92), 0, 0, 0, 0]);
        aoa.push(['', '', 'CB', it.wPlans[0], it.wPlans[1], it.wPlans[2], it.wPlans[3], it.wPlans[4]]);
      }
      XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(aoa), ln.slice(0, 31));
    }
    XLSX.writeFile(wb, crmPath);
  }

  // 8. Mb51.xlsx (Actual production movements 101 '+' and 102 '-' for Dec 1..5, 2026 + RMPM receipts)
  const mb51Path = path.join(INPUT_DIR, 'Mb51.xlsx');
  const rmpmCatalog = [
    { part: '9100401', desc: 'Stator Coil Winding Assembly CWA400', supp: 'Valeo Stators GmbH', proj: 'CWA 400', comm: 13000, stock: 1420, dailyPlan: 500, remark: 'Critical', reason: 'Air freight customs delay at Frankfurt hub', action: 'Expedited clearance & split shipment booked on LH8410', resp: 'R. Kulkarni (SCM)' },
    { part: '9100405', desc: 'PCB Controller Module Gen-3', supp: 'KSPG Electronics', proj: 'CWA 200 / 400', comm: 25000, stock: 2150, dailyPlan: 950, remark: 'Critical', reason: 'MOSFET allocation constraint from tier-2 fab', action: 'Daily pull allocation locked with supplier plant head', resp: 'S. Deshmukh (Purchase)' },
    { part: '9100512', desc: 'Brushless Rotor Magnet Neodymium', supp: 'Hitachi Metals', proj: 'ETB & CWA', comm: 18500, stock: 4850, dailyPlan: 700, remark: 'Monitor', reason: 'Transit vessel delayed by 48 hrs at JNPT', action: 'Buffer stock released; container prioritized at port', resp: 'A. Sharma (Logistics)' },
    { part: '9100622', desc: 'Stainless Valve Seat Forging EGR', supp: 'Bharat Forge', proj: 'EGR Gen-3', comm: 11000, stock: 780, dailyPlan: 420, remark: 'Critical', reason: 'Die maintenance downtime at vendor press line', action: 'Second tool activated; night shift dispatch scheduled', resp: 'V. Patil (SQA)' },
    { part: '9100788', desc: 'High-Temp Viton O-Ring Seal Kit', supp: 'Freudenberg Sealing', proj: 'Solenoid SDV', comm: 40000, stock: 9600, dailyPlan: 1500, remark: 'Monitor', reason: 'Normal schedule tracking', action: 'Maintain 6-day safety buffer', resp: 'M. Joshi (SCM)' },
  ];

  if (!fs.existsSync(mb51Path)) {
    const mbRows: any[] = [];
    const ratiosByDay: Record<number, number[]> = {
      1: [0.96, 0.92, 0.98, 0.89, 0.94, 0.91, 1.02, 0.95, 0.88, 0.97, 0.95],
      2: [0.94, 0.95, 0.91, 0.87, 0.93, 0.96, 0.99, 0.92, 0.90, 0.94, 0.96],
      3: [0.98, 0.89, 0.95, 0.91, 0.85, 0.94, 0.97, 0.94, 0.92, 0.98, 0.93],
      4: [0.92, 0.94, 0.96, 0.86, 0.90, 0.92, 1.01, 0.96, 0.89, 0.95, 0.97],
      5: [0.95, 0.91, 0.94, 0.90, 0.88, 0.95, 0.98, 0.93, 0.91, 0.96, 0.94],
    };
    for (let d = 1; d <= 5; d++) {
      const iso = `2026-12-0${d}`;
      catalog.forEach((item, idx) => {
        const dailyTarget = Math.round(item.mPlan / 27);
        const ratio = ratiosByDay[d][idx] || 0.93;
        const gross101 = Math.round(dailyTarget * ratio) + 8;
        mbRows.push({
          'Posting Date': iso,
          'Material': item.part,
          'Material Description': item.desc,
          'Movement type': 101,
          'Quantity in UnE': gross101,
        });
        mbRows.push({
          'Posting Date': iso,
          'Material': item.part,
          'Material Description': item.desc,
          'Movement type': 102,
          'Quantity in UnE': 8,
        });
      });

      // Also add RMPM receipts in MB51 so RMPM tab actuals populate from MB51
      rmpmCatalog.forEach((rm, rIdx) => {
        const recQty = Math.round(rm.dailyPlan * (rIdx % 2 === 0 ? 0.92 : 1.04));
        mbRows.push({
          'Posting Date': iso,
          'Material': rm.part,
          'Material Description': rm.desc,
          'Movement type': 101,
          'Quantity in UnE': recQty,
        });
      });
    }
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(mbRows), 'MB51');
    XLSX.writeFile(wb, mb51Path);
  }

  // 9. MB52.xlsx (Plant Stock for RMPM and FG parts)
  const mb52Path = path.join(INPUT_DIR, 'MB52.xlsx');
  if (!fs.existsSync(mb52Path)) {
    const mb52Rows = [
      ...rmpmCatalog.map((r) => ({
        'Material': r.part,
        'Unrestricted': Math.round(r.stock * 0.85),
        'In Quality Insp.': Math.round(r.stock * 0.15),
        'Blocked': 0,
      })),
      { 'Material': '9200101', 'Unrestricted': 640, 'In Quality Insp.': 120, 'Blocked': 0 },
      { 'Material': '9200104', 'Unrestricted': 410, 'In Quality Insp.': 80, 'Blocked': 0 },
      { 'Material': '9200109', 'Unrestricted': 920, 'In Quality Insp.': 0, 'Blocked': 0 },
    ];
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(mb52Rows), 'MB52');
    XLSX.writeFile(wb, mb52Path);
  }

  // 10. Critical_RMPM_Input.xlsx (4 sheets: Daily_Plan, Additional_Critical_Parts, Hyundai_Stock, Solean_Stock)
  const rmpmPath = path.join(INPUT_DIR, 'Critical_RMPM_Input.xlsx');
  if (!fs.existsSync(rmpmPath)) {
    const wb = XLSX.utils.book_new();

    // Sheet 1: Daily_Plan
    const s1Rows: any[] = [];
    rmpmCatalog.forEach((rm, idx) => {
      const rowObj: Record<string, any> = {
        'Sr. No': idx + 1,
        'Part Number': rm.part,
        'Part Description': rm.desc,
        'Supplier': rm.supp,
        'Project': rm.proj,
        'Month Commitment': rm.comm,
        'Plant Stock': rm.stock,
        'Stock / Sub-Note': 'Includes Q-Insp',
        'Remark': rm.remark,
        'Reason': rm.reason,
        'Action Plan': rm.action,
        'Responsible / Support': rm.resp,
      };
      for (let d = 1; d <= 31; d++) {
        const dt = new Date(Date.UTC(2026, 11, d));
        const isSun = dt.getUTCDay() === 0;
        const iso = dt.toISOString().slice(0, 10);
        rowObj[iso] = isSun ? 0 : rm.dailyPlan;
      }
      s1Rows.push(rowObj);
    });
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(s1Rows), 'Daily_Plan');

    // Sheet 2: Additional_Critical_Parts (header at row index 2)
    const s2Aoa: any[][] = [
      ['OTHER CRITICAL RMPM PARTS MONITORING'],
      ['Updated December 2026'],
      ['Part Number', 'Part Description', 'Supplier', 'Current Stock', 'ETA / Supply Status & Remarks', 'Status'],
      ['9200101', 'Die-Cast Cover Plate ETB', 'Endurance Technologies', 760, 'Next lot 1,500 Nos in transit — ETA 06-Dec morning', 'Critical'],
      ['9200104', 'Connector Housing 4-Pin Waterproof', 'TE Connectivity', 490, 'Air shipment landed at Mumbai Airport; custom clearance today', 'Critical'],
      ['9200109', 'Return Spring Stainless SUS304', 'NHK Spring India', 920, 'Weekly milk-run vehicle scheduled on 07-Dec', 'Monitor'],
    ];
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(s2Aoa), 'Additional_Critical_Parts');

    // Sheet 3: Hyundai_Stock (header at row index 2)
    const s3Aoa: any[][] = [
      ['HYUNDAI STOCK COVERAGE MONITORING'],
      ['Threshold: <6.5d Red | 6.5-8.0d Yellow | >8.0d Green'],
      ['Project / Customer', 'HMI / Hitro Stock', 'Transit Stock', 'Daily Requirement'],
      ['Hyundai Venue / Creta EGR Module', 3240, 1440, 720],
      ['Hyundai i20 / Alcazar ETB Assembly', 4100, 1850, 820],
      ['Kia Seltos / Carens Coolant Pump CWA', 5200, 2100, 850],
    ];
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(s3Aoa), 'Hyundai_Stock');

    // Sheet 4: Solean_Stock (header at row index 2)
    const s4Aoa: any[][] = [
      ['SOLEAN WAREHOUSE STOCK MONITORING'],
      ['December 2026'],
      ['Supplier', 'Part / Item', 'Stock at Solean', 'Monthly Receipt', 'Remarks'],
      ['SOLEAN Hub Germany', '70010451 - CWA 400 Sub-Components Kit', 3400, 6200, 'Buffer sufficient for W2 & W3 assembly'],
      ['SOLEAN Hub Germany', '70030511 - EGR Actuator Motor Core', 1850, 4100, 'Container #HLXU492011 docking on 09-Dec'],
      ['SOLEAN Hub Czech', '70050101 - Precision Solenoid Armature', 5100, 8500, 'On track against monthly call-off'],
    ];
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(s4Aoa), 'Solean_Stock');

    XLSX.writeFile(wb, rmpmPath);
  }

  // 11. Seed initial 4M Deviations if DB & Excel are empty
  const existingDevs = getDeviationsFromDb();
  if (existingDevs.length === 0 && !fs.existsSync(DEVIATION_XLSX)) {
    const seedDevs = [
      {
        'Entry_ID': 'DEV_SEED_1',
        'Key': 'PART::MF1::70010451',
        'Level': 'PART',
        'Mini Factory': 'MF1',
        'Product Number': '70010451',
        'Product Name': 'CWA 400 Electrical Water Pump',
        '4M Category': 'Material',
        'Issues': 'Stator coil sub-assembly short supply due to Frankfurt air-freight backlog (-185 Nos)',
        'Action Taken': 'Split lot cleared via express courier; Sunday overtime shift scheduled on CWA Line 1',
        'Responsible': 'R. Kulkarni / P. Mane',
        'Target Date': '2026-12-08',
        'Recoverable': 'Yes',
        'Escalation': 'Supply Chain / Purchase',
        'Status': 'In Progress',
      },
      {
        'Entry_ID': 'DEV_SEED_2',
        'Key': 'PART::MF2::70030511',
        'Level': 'PART',
        'Mini Factory': 'MF2',
        'Product Number': '70030511',
        'Product Name': 'EGR Valve Assembly Gen-3',
        '4M Category': 'Machine',
        'Issues': 'Laser welding station #2 servo drive fault caused 2.5 hrs unplanned stoppage',
        'Action Taken': 'Replaced servo amplifier from critical spares & recalibrated weld penetration',
        'Responsible': 'M. Shinde (Maint)',
        'Target Date': '2026-12-06',
        'Recoverable': 'Yes',
        'Escalation': 'Maintenance Head',
        'Status': 'In Progress',
      },
      {
        'Entry_ID': 'DEV_SEED_3',
        'Key': 'MF::MF3::ALL',
        'Level': 'MF',
        'Mini Factory': 'MF3',
        'Product Number': 'ALL',
        'Product Name': 'Mini Factory Summary',
        '4M Category': 'Man',
        'Issues': 'Unplanned absenteeism in Shift B (4 operators absent on Solenoid testing stations)',
        'Action Taken': 'Cross-trained relieving operators deployed from Vacuum Pump cell; HR counseling initiated',
        'Responsible': 'K. Jadhav (Prod)',
        'Target Date': '2026-12-07',
        'Recoverable': 'Yes',
        'Escalation': 'Plant Head',
        'Status': 'Open',
      },
      {
        'Entry_ID': 'DEV_SEED_4',
        'Key': 'PART::Machining::80090111',
        'Level': 'PART',
        'Mini Factory': 'Machining',
        'Product Number': '80090111',
        'Product Name': 'Machined Aluminium Housing CWA',
        '4M Category': 'Method',
        'Issues': 'Fixture clamping cycle time drift during tool wear compensation on Makino HMC-03',
        'Action Taken': 'Updated CNC macro offset logic & optimized hydraulic clamping pressure',
        'Responsible': 'D. Sawant (PE)',
        'Target Date': '2026-12-06',
        'Recoverable': 'Yes',
        'Escalation': 'None',
        'Status': 'Open',
      },
    ];
    seedDevs.forEach((d) => saveDeviationToDb(d));
  } else {
    syncDeviationsFromExcelToDb();
  }

  // 12. Manpower Data folder: Manpower Requirement.xlsx + 4 folders (MF1, MF2, MF3, Machining)
  const mpReqPath = path.join(MANPOWER_DIR, 'Manpower Requirement.xlsx');
  if (!fs.existsSync(mpReqPath)) {
    const reqAoa = [
      ['MANPOWER REQUIREMENT PLAN — 2026'],
      ['Mini Factory', 'Nov 2026', 'Dec 2026'],
      ['MF1', 14, 15],
      ['MF2', 12, 13],
      ['MF3', 11, 12],
      ['Machining', 9, 10],
    ];
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(reqAoa), 'Requirement');
    XLSX.writeFile(wb, mpReqPath);
  }

  const mpFolders: Array<{ folder: string; count: number; prefix: string; names: string[] }> = [
    {
      folder: 'MF1',
      count: 16,
      prefix: 'E10',
      names: [
        'Amit Patil', 'Sagar Kadam', 'Rohit Shinde', 'Nilesh Pawar',
        'Pravin Jadhav', 'Swapnil More', 'Ganesh Chavan', 'Vikas Bhosale',
        'Mahesh Gaikwad', 'Sachin Salunkhe', 'Rahul Thorat', 'Kiran Nikam',
        'Deepak Mane', 'Yogesh Jagtap', 'Santosh Sawant', 'Ajay Kulkarni',
      ],
    },
    {
      folder: 'MF2',
      count: 14,
      prefix: 'E20',
      names: [
        'Vijay Deshmukh', 'Sandeep Kale', 'Tushar Sonawane', 'Manoj Shinde',
        'Ramesh Wagh', 'Ashok Bhor', 'harshal Londhe', 'Prashant Raut',
        'Chetan Ghorpade', 'Dinesh Shelke', 'Umesh Phadtare', 'Nitin Bankar',
        'PankajMhatre', 'Suraj Kumbhar',
      ],
    },
    {
      folder: 'MF3',
      count: 13,
      prefix: 'E30',
      names: [
        'Omkar Nalawade', 'Akshay Zende', 'Tejas Tambe', 'Shubham Dhumal',
        'Mayur Gawade', 'kunal Pisal', 'vishal Shirke', 'Abhijit Sutar',
        'Sushant कदम', 'Rohan Sabale', 'Navnath Hagawane', 'aniket Todkar',
        'Gaurav Tupe',
      ],
    },
    {
      folder: 'Machining',
      count: 11,
      prefix: 'E40',
      names: [
        'Dattatray Mule', 'Somnath Khaire', 'Baban Pathare', 'Sunil Dhawale',
        'Dilip Tingre', 'Rajendra Kawade', 'Kailas Galande', 'Shankar Harpale',
        'Mohan Walunj', 'Arun Choudhari', 'Satish Ghule',
      ],
    },
  ];

  for (const mfCfg of mpFolders) {
    const unitDir = path.join(MANPOWER_DIR, mfCfg.folder);
    if (!fs.existsSync(unitDir)) {
      fs.mkdirSync(unitDir, { recursive: true });
    }
    const attFile = path.join(unitDir, `${mfCfg.folder}_Attendance_Dec2026.xlsx`);
    if (!fs.existsSync(attFile)) {
      const headers = ['S.No', 'Emp. No.', 'Employee Name', 'Category', '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05'];
      const rows: any[][] = [headers];
      mfCfg.names.forEach((nm, idx) => {
        const empNo = `${mfCfg.prefix}${String(idx + 1).padStart(2, '0')}`;
        const cat = idx < Math.ceil(mfCfg.names.length * 0.65) ? 'On-Roll' : 'Contract / NAPS';
        const shiftNum = (idx % 3) + 1; // 1, 2, or 3
        let d1 = String(shiftNum);
        let d2 = String(shiftNum);
        let d3 = String(shiftNum);
        let d4 = String(shiftNum);
        let d5 = String(shiftNum);

        // Create realistic chronic absentees (3+ consecutive absences) and planned leaves
        if (idx === mfCfg.names.length - 1) {
          d2 = `A${shiftNum}`;
          d3 = `A${shiftNum}`;
          d4 = `A${shiftNum}`;
          d5 = `A${shiftNum}`;
        } else if (idx === mfCfg.names.length - 2) {
          d1 = `A${shiftNum}`;
          d3 = `A${shiftNum}`;
          d5 = `A${shiftNum}`;
        } else if (idx === 2) {
          d3 = `L${shiftNum}`;
          d4 = `L${shiftNum}`;
        } else if (idx === 5) {
          d4 = `A${shiftNum}`;
        } else if (idx === 7) {
          d2 = 'OFF';
        }

        rows.push([idx + 1, empNo, nm, cat, d1, d2, d3, d4, d5]);
      });
      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(rows), 'Attendance');
      XLSX.writeFile(wb, attFile);
    }
  }
}
