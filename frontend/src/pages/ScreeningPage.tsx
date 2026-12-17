import { Box, Paper, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/endpoints';
import { ErrorNotice } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';

export function ScreeningPage() {
  usePageTitle(SCREENS.screening.title);
  const { data, error, isSuccess } = useQuery({ queryKey: ['screening'], queryFn: api.screening });
  const hits = data ?? [];

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.screening.title}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        Counterparties in the masked ledger that match a sanctions or PEP entry. Matches are leads for review, not findings.
      </Typography>

      <ErrorNotice error={error} />
      {isSuccess && hits.length === 0 && <Typography>No sanctions or PEP hits.</Typography>}

      {hits.length > 0 && (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small" aria-label="Sanctions and PEP hits">
            <TableHead>
              <TableRow>
                <TableCell>Account</TableCell>
                <TableCell>Transaction</TableCell>
                <TableCell>Counterparty (masked)</TableCell>
                <TableCell>List entry</TableCell>
                <TableCell align="right">Score</TableCell>
                <TableCell>Match type</TableCell>
                <TableCell>Date</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {hits.map((h) => (
                <TableRow key={`${h.txn_id}-${h.entity_name}`} hover>
                  <TableCell>{h.account_id}</TableCell>
                  <TableCell>{h.txn_id}</TableCell>
                  <TableCell>{h.counterparty}</TableCell>
                  <TableCell>{h.entity_name}</TableCell>
                  <TableCell align="right">{Math.round(h.score * 100)}%</TableCell>
                  <TableCell>{nice(h.match_type)}</TableCell>
                  <TableCell>{h.timestamp}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );
}
