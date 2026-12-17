import { Typography } from '@mui/material';
import type { DraftGuidance } from './types';

/** The passages the model was shown for a draft (FR-RAG-07), or a plain note that none were. */
export function DraftGuidanceNote({ guidance }: { guidance: DraftGuidance | undefined }) {
  if (!guidance || guidance.status === 'not_configured') {
    return <Typography>Guidance: none was added to the prompt.</Typography>;
  }
  if (guidance.passages.length === 0) {
    return <Typography>Guidance: none was added ({guidance.status.replace(/_/g, ' ')}).</Typography>;
  }
  return (
    <Typography>
      Guidance shown to the model: {guidance.passages.map((p) => `${p.doc_id} v${p.version} (${p.passage_id})`).join(', ')}
    </Typography>
  );
}
