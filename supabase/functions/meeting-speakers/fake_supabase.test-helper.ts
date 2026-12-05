// An in-memory stand-in for the few supabase-js calls meeting-speakers makes, for index.test.ts (never deployed).
export const state = {
  rows: [] as Record<string, any>[],
  files: new Map<string, string>(),
  user: "u1",
  pro: true,
  uploadFails: false,
};

let seq = 0;
const uuid = () => `00000000-0000-4000-8000-${String(++seq).padStart(12, "0")}`;

export function reset() {
  state.rows.length = 0;
  state.files.clear();
  state.user = "u1";
  state.pro = true;
  state.uploadFails = false;
}

class Query {
  op = "select";
  payload: any = null;
  wantRows = false;
  lim = Infinity;
  filters: ((r: Record<string, any>) => boolean)[] = [];
  table: string;
  constructor(table: string) { this.table = table; }
  select(_cols?: string) { if (this.op !== "select") this.wantRows = true; return this; }
  update(p: any) { this.op = "update"; this.payload = p; return this; }
  insert(p: any) { this.op = "insert"; this.payload = p; return this; }
  eq(c: string, v: unknown) { this.filters.push((r) => r[c] === v); return this; }
  is(c: string, v: unknown) { this.filters.push((r) => (r[c] ?? null) === v); return this; }
  lt(c: string, v: any) { this.filters.push((r) => r[c] < v); return this; }
  gte(c: string, v: any) { this.filters.push((r) => r[c] >= v); return this; }
  in(c: string, vs: unknown[]) { this.filters.push((r) => vs.includes(r[c])); return this; }
  limit(n: number) { this.lim = n; return this; }
  run(): Record<string, any>[] {
    if (this.op === "insert") {
      const row = { id: uuid(), created_at: new Date().toISOString(), status: "uploading", provider: "elevenlabs",
                    seconds: 0, bytes: 0, request_id: null, transcription_id: null, error: null, finished_at: null,
                    language: null, started_at: null, checked_at: null, ...this.payload };
      state.rows.push(row);
      return [{ ...row }];
    }
    const hit = state.rows.filter((r) => this.filters.every((f) => f(r))).slice(0, this.lim);
    if (this.op === "update") for (const r of hit) Object.assign(r, this.payload);
    return hit.map((r) => ({ ...r }));
  }
  maybeSingle() { return Promise.resolve({ data: this.run()[0] ?? null, error: null }); }
  single() {
    const d = this.run();
    return Promise.resolve({ data: d[0] ?? null, error: d.length ? null : { message: "no row" } });
  }
  then(ok: (v: any) => any, bad?: (e: any) => any) {
    const d = this.run();
    return Promise.resolve({ data: this.op === "update" && !this.wantRows ? null : d, error: null }).then(ok, bad);
  }
}

const storage = {
  from: (_bucket: string) => ({
    upload: async (path: string, blob: Blob) => {
      if (state.uploadFails) return { data: null, error: { message: "upload failed" } };
      state.files.set(path, await blob.text());
      return { data: { path }, error: null };
    },
    remove: async (paths: string[]) => {
      for (const p of paths) state.files.delete(p);
      return { data: [], error: null };
    },
    download: async (path: string) => state.files.has(path)
      ? { data: new Blob([state.files.get(path)!]), error: null } : { data: null, error: { message: "not found" } },
    createSignedUrl: async (path: string) => state.files.has(path)
      ? { data: { signedUrl: `https://store.test/${path}?token=t` }, error: null }
      : { data: null, error: { message: "not found" } },
    createSignedUploadUrl: async (path: string) => ({ data: { signedUrl: `https://store.test/upload/${path}` }, error: null }),
  }),
};

export function createClient(_url: string, _key: string, _opts?: unknown) {
  return {
    from: (table: string) => new Query(table),
    storage,
    auth: { getUser: async () => ({ data: { user: { id: state.user } }, error: null }) },
    rpc: async (fn: string) => ({ data: fn === "is_pro" ? state.pro : null, error: null }),
  };
}
