// Types and loaders for the files written by `cnm build` into public/data/.

export type NodeType =
  | "nonprofit"
  | "funder"
  | "federal_agency"
  | "state_local_agency"
  | "tribal_nation"
  | "coalition"
  | "dataset";

export type EdgeType =
  | "grant"
  | "federal_award"
  | "federal_subaward"
  | "co_held_easement"
  | "related_org"
  | "coalition_member"
  | "data_sharing"
  | "partnership";

export interface NodeRec {
  id: string;
  name: string;
  type: NodeType;
  x: number;
  y: number;
  budget?: number;
  basis?: string;
  form?: string;
  fy?: number;
  rev?: number;
  assets?: number;
  ein?: string;
  ntee?: string;
  city?: string;
  st?: string;
  web?: string;
  url?: string;
  region?: boolean;
  core?: boolean;
  acc?: boolean;
  acc_since?: string;
  noein?: boolean;
  deg?: number;
  wdeg?: number;
  btw?: number;
  comm?: number;
  bridge?: number;
  iso?: boolean;
  "in$"?: number;
  "out$"?: number;
  fee?: number;
  esmt?: number;
  oth?: number;
  parcels?: number;
  new22?: number;
  new22ac?: number;
  nopad?: boolean;
  /** Acre-weighted center of the organization's mapped land (lon, lat), if it holds any. */
  ax?: number;
  ay?: number;
}

export interface DataSharing {
  snapshot_year: number;
  provenance: { dataset: string; records: number; oldest: number | null; newest: number | null; acres: number }[];
  recent: {
    parcels: number; acres: number;
    by_type: Record<string, { parcels: number; acres: number }>;
    top: { node_id: string; name: string; parcels: number; acres: number }[];
  };
  missing_from_padus: { orgs: number; of_orgs: number; acres: number; list: { node_id: string; name: string; parcels: number; acres: number }[] };
}

/** Measured PAD-US coverage of state-layer parcels (scripts/padus_overlay.py --web). */
export interface PadusGap {
  padus_release: string;
  thresholds: { missing_below: number; covered_from: number };
  snapshot_year: number;
  parcels: number;
  by_class: Record<"covered" | "missing" | "partly covered", { parcels: number; acres_outside: number }>;
  after_snapshot: { parcels: number; covered: number };
  earlier_acres_outside: number;
  /** State-layer OBJECTID -> ["m" missing | "p" partly covered, share PAD-US covers]. */
  gap: Record<string, ["m" | "p", number]>;
}

export interface EdgeRec {
  id: string;
  s: string;
  t: string;
  type: EdgeType;
  dir?: boolean;
  n: number;
  amt?: number;
  ac?: number;
  y0?: number;
  y1?: number;
  yrs?: Record<string, [number, number]>;
  status: string;
  sub?: string[];
}

// [source_name, year, amount, url, status, program, acres, subtype, quote]
export type Evidence = [string, number | null, number | null, string | null, string, string | null, number | null, string | null, string | null];

export interface SankeyRow {
  a: string; an: string; p: string; r: string; rn: string; pl: string; y: number | null; amt: number; n: number;
}

export interface RankItem { node_id: string; name: string; node_type: NodeType; [k: string]: unknown }

export interface Community { id: number; size: number; label: string; top: string[]; types: Record<string, number> }

export interface SourceMeta { key: string; name: string; as_of: string; retrieved?: string; url: string; license: string }

export interface Curve { threshold: number; accepted: number; coverage: number; precision: number | null }

export interface Summary {
  generated: string;
  region: { state: string; name: string };
  graph: { nodes: number; edges: number; connected_nodes: number; components: number; density: number };
  communities: Community[];
  top_degree: RankItem[];
  top_weighted: RankItem[];
  top_betweenness: RankItem[];
  bridges: RankItem[];
  isolates: { node_id: string; name: string; form_type: string | null }[];
  counts: {
    nodes_by_type: Record<string, number>;
    evidence_by_type: Record<string, number>;
    evidence_by_status: Record<string, number>;
    core_orgs: number; core_990n: number; core_990ez: number; core_no_size: number;
    isolates: number; name_only_nodes: number; year_min: number; year_max: number;
  };
  sources: SourceMeta[];
  data_sharing: DataSharing;
  entity_resolution: {
    gold_pairs: number; conservation_pairs: number; auto_accept: number; review_floor: number;
    with_address: Curve[]; state_hint_only: Curve[]; state_hint_only_conservation: Curve[];
    labeled: null | { n: number; by_band: { band: string; n: number; correct: number; precision: number }[] };
  } | null;
}

export interface AppConfig {
  suggest?: {
    formAction?: string;
    fields?: { org_a: string; org_b: string; kind: string; source_url: string; note: string };
  };
}

const base = "data/";

async function getJSON<T>(name: string): Promise<T> {
  const res = await fetch(base + name);
  if (!res.ok) throw new Error(`Could not load ${name} (${res.status})`);
  return (await res.json()) as T;
}

export const loadCore = () =>
  Promise.all([getJSON<NodeRec[]>("nodes.json"), getJSON<EdgeRec[]>("edges.json"), getJSON<Summary>("summary.json")]);

let evidenceP: Promise<Record<string, Evidence[]>> | null = null;
export const loadEvidence = () => (evidenceP ??= getJSON<Record<string, Evidence[]>>("evidence.json"));

let gapP: Promise<PadusGap | null> | null = null;
/** Optional: the map and panel work without it. */
export const loadPadusGap = () => (gapP ??= getJSON<PadusGap>("padus_gap.json").catch(() => null));

let sankeyP: Promise<SankeyRow[]> | null = null;
export const loadSankey = () => (sankeyP ??= getJSON<SankeyRow[]>("sankey.json"));

export const loadConfig = async (): Promise<AppConfig> => {
  try {
    const res = await fetch("config.json");
    return res.ok ? ((await res.json()) as AppConfig) : {};
  } catch {
    return {};
  }
};

export const EDGE_LABELS: Record<EdgeType, string> = {
  grant: "Grants (990)",
  federal_award: "Federal awards",
  federal_subaward: "Federal subawards",
  co_held_easement: "Co-held land",
  related_org: "Related orgs",
  coalition_member: "Coalition listing",
  data_sharing: "Data sharing",
  partnership: "Partnerships (suggested or from text)",
};

export const TYPE_LABELS: Record<NodeType, string> = {
  nonprofit: "Nonprofit",
  funder: "Funder",
  federal_agency: "Federal agency",
  state_local_agency: "State or local body",
  tribal_nation: "Tribal nation",
  coalition: "Coalition",
  dataset: "Dataset",
};

export const STATUS_LABELS: Record<string, string> = {
  verified_record: "record with matching IDs",
  auto_matched: "name-matched (automatic)",
  name_only: "name only, no IRS record",
  unverified_text: "from text, unverified",
  reviewed_text: "from text, reviewed",
  user_suggestion: "suggested, reviewed",
};
