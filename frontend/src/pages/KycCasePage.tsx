import { Box, Paper, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from '@tanstack/react-router';
import { kycApplications } from '../api/kycApplications';
import { sessionQueryOptions } from '../api/session';
import { isOfficer } from '../auth/roles';
import { ErrorNotice } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { KycDecisionPanel } from '../features/KycDecisionPanel';
import { KycResultView } from '../features/KycResultView';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';

export function KycCasePage() {
  usePageTitle(SCREENS.kycCase.title);
  const { kycId } = useParams({ from: '/shell/kyc/$kycId' });
  const navigate = useNavigate();
  const { data: session } = useQuery(sessionQueryOptions);
  const officer = isOfficer(session?.roles ?? []);

  const { data: record, error } = useQuery({
    queryKey: ['onboarding', 'case', kycId],
    queryFn: () => kycApplications.get(kycId),
    retry: false,
  });

  if (error) {
    return (
      <Box component="section" aria-labelledby="page-title">
        <Typography variant="h1" id="page-title">
          {SCREENS.kycCase.title}
        </Typography>
        <ErrorNotice error={error} />
        <Typography>
          <Link to="/kyc">Back to KYC</Link>
        </Typography>
      </Box>
    );
  }
  if (!record) {
    return <Typography>Loading record...</Typography>;
  }

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        Onboarding record {record.id}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5 }}>
        No ID numbers are collected or shown. The mobile number is masked.
      </Typography>

      <Paper variant="outlined" sx={{ p: 2, mt: 3 }}>
        <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
          Customer
        </Typography>
        <Typography>Name: {record.customer.full_name}</Typography>
        <Typography>Mobile (masked): {record.customer.mobile}</Typography>
        <Typography>Document: {nice(record.customer.document_type)}</Typography>
        <Typography>ID verification: {nice(record.customer.id_verification)}</Typography>
        <Typography>Photo stored: {record.photo_stored ? 'yes' : 'no'}</Typography>
      </Paper>

      <Paper variant="outlined" sx={{ p: 2, mt: 3 }} component="section" aria-label="Screening result">
        <Typography variant="h2" sx={{ fontSize: '1.125rem', fontWeight: 700, mb: 1 }}>
          Screening result
        </Typography>
        <KycResultView result={record.result} />
      </Paper>

      <KycDecisionPanel
        id={record.id}
        decision={record.decision}
        officer={officer}
        onErased={() => void navigate({ to: '/kyc' })}
      />

      <Typography variant="body2" sx={{ mt: 3 }}>
        <Link to="/kyc">Back to KYC</Link>
      </Typography>
    </Box>
  );
}
