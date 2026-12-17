import { Box, Typography } from '@mui/material';
import { Link, useParams } from '@tanstack/react-router';
import { usePageTitle } from '../components/usePageTitle';
import { DraftingJobPanel } from '../features/sar/DraftingJobPanel';
import { SarDraftEditor } from '../features/sar/SarDraftEditor';
import { SCREENS } from '../routes/screens';

/** `/cases/:caseId/sar/new` starts a drafting job; any other ID opens that draft's editor. */
export function SarEditorPage() {
  usePageTitle(SCREENS.sarDraft.title);
  const { caseId, draftId } = useParams({ from: '/shell/cases/$caseId/sar/$draftId' });

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.sarDraft.title}
      </Typography>
      {draftId === 'new' ? <DraftingJobPanel caseId={caseId} /> : <SarDraftEditor draftId={draftId} />}
      <Typography variant="body2" sx={{ mt: 3 }}>
        <Link to="/cases/$caseId" params={{ caseId }}>
          Back to the case
        </Link>
      </Typography>
    </Box>
  );
}
