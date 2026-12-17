// Response shapes of the guidance API (backend/app/modules/sar/schemas/views.py).
// Text is rendered as React children, never as HTML.

export type GuidanceStatus = 'used' | 'below_floor' | 'no_query' | 'not_configured' | 'unavailable';

/** One passage with its citation. `usage_terms` is the document's licence. */
export interface GuidancePassage {
  doc_id: string;
  version: number;
  passage_id: string;
  title: string;
  source: string;
  usage_terms: string;
  text: string;
  score: number;
}

export interface GuidancePanelData {
  status: GuidanceStatus;
  passages: GuidancePassage[];
}

/** Which passages the model was shown for a draft (IDs only). */
export interface DraftGuidance {
  status: GuidanceStatus;
  passages: { doc_id: string; version: number; passage_id: string }[];
}
