import {
  Box,
  Button,
  Checkbox,
  FormControl,
  InputLabel,
  MenuItem,
  OutlinedInput,
  Paper,
  Select,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { api } from '../api/endpoints';
import { ErrorNotice } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { SCREENS } from '../routes/screens';
import {
  distinct,
  filterFindings,
  NO_FILTER,
  screeningFor,
  sortFindings,
  transactionsFor,
  type FindingFilter,
} from '../features/findings';
import { formatUsd, nice } from '../lib/format';
import { tokens } from '../theme/tokens';

export function FindingsPage() {
  usePageTitle(SCREENS.alerts.title);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const findingsQuery = useQuery({ queryKey: ['findings'], queryFn: api.findings });
  const screeningQuery = useQuery({ queryKey: ['screening'], queryFn: api.screening });
  const transactionsQuery = useQuery({ queryKey: ['transactions'], queryFn: api.transactions });

  const [filter, setFilter] = useState<FindingFilter>(NO_FILTER);
  const [selected, setSelected] = useState<string[]>([]);

  const createCase = useMutation({
    mutationFn: (accountId: string) => api.createCase(accountId),
    onSuccess: async (record) => {
      // Wait for the case list to refetch, so the workspace never renders "Case not found" for a new case.
      await queryClient.invalidateQueries({ queryKey: ['cases'] });
      await navigate({ to: '/cases/$caseId', params: { caseId: record.case_id } });
    },
  });

  const findings = findingsQuery.data ?? [];
  const screening = screeningQuery.data ?? [];
  const transactions = transactionsQuery.data ?? [];
  const shown = sortFindings(filterFindings(findings, filter));
  const accounts = distinct(findings.map((f) => f.account_id));
  const typologies = distinct(findings.map((f) => f.typology));
  const severities = ['high', 'medium', 'low'].filter((s) => findings.some((f) => f.severity === s));
  const frame = transactionsFor(transactions, selected);
  const loadError = findingsQuery.error ?? screeningQuery.error ?? transactionsQuery.error;

  const toggle = (account: string) =>
    setSelected((current) => (current.includes(account) ? current.filter((a) => a !== account) : [...current, account]));

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.alerts.title}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        Typologies found in the masked ledger. Select one account to draft a SAR.
      </Typography>

      {loadError && <ErrorNotice error={loadError} />}

      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', mb: 3 }}>
        <Metric label="Flagged accounts" value={accounts.length} />
        <Metric label="Typology findings" value={findings.length} />
        <Metric label="High severity" value={findings.filter((f) => f.severity === 'high').length} />
        <Metric label="Sanctions / PEP hits" value={screening.length} />
      </Box>

      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', mb: 2 }}>
        <MultiFilter
          label="Filter by account"
          options={accounts}
          value={filter.accounts}
          onChange={(accountsValue) => setFilter({ ...filter, accounts: accountsValue })}
        />
        <MultiFilter
          label="Filter by typology"
          options={typologies}
          format={nice}
          value={filter.typologies}
          onChange={(typologiesValue) => setFilter({ ...filter, typologies: typologiesValue })}
        />
        <MultiFilter
          label="Filter by severity"
          options={severities}
          format={nice}
          value={filter.severities}
          onChange={(severitiesValue) => setFilter({ ...filter, severities: severitiesValue })}
        />
      </Box>

      {findingsQuery.isSuccess && findings.length === 0 && <Typography>No typologies detected.</Typography>}

      {shown.length > 0 && (
        <>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Showing {shown.length} of {findings.length} findings
          </Typography>
          <TableContainer component={Paper} variant="outlined">
            <Table size="small" aria-label="Typology findings">
              <TableHead>
                <TableRow>
                  <TableCell padding="checkbox" />
                  <TableCell>Account</TableCell>
                  <TableCell>Typology</TableCell>
                  <TableCell>Severity</TableCell>
                  <TableCell>Transactions</TableCell>
                  <TableCell>First seen</TableCell>
                  <TableCell>Last seen</TableCell>
                  <TableCell>Summary</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {shown.map((f) => (
                  <TableRow key={`${f.account_id}-${f.typology}`} hover>
                    <TableCell padding="checkbox">
                      <Checkbox
                        checked={selected.includes(f.account_id)}
                        onChange={() => toggle(f.account_id)}
                        slotProps={{ input: { 'aria-label': `Select account ${f.account_id}` } as React.InputHTMLAttributes<HTMLInputElement> }}
                      />
                    </TableCell>
                    <TableCell>{f.account_id}</TableCell>
                    <TableCell>{nice(f.typology)}</TableCell>
                    <TableCell>
                      <SeverityText severity={f.severity} />
                    </TableCell>
                    <TableCell>{f.txn_ids.join(', ')}</TableCell>
                    <TableCell>{f.first_timestamp}</TableCell>
                    <TableCell>{f.last_timestamp}</TableCell>
                    <TableCell sx={{ minWidth: 280 }}>{f.summary}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </>
      )}

      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, mt: 3, flexWrap: 'wrap' }}>
        <Button
          variant="contained"
          disabled={selected.length !== 1 || createCase.isPending}
          onClick={() => createCase.mutate(selected[0])}
        >
          {createCase.isPending ? 'Running the three-agent pipeline...' : 'Investigate and draft SAR'}
        </Button>
        {selected.length !== 1 && (
          <Typography variant="body2" color="text.secondary">
            Select exactly one account to draft a SAR.
          </Typography>
        )}
      </Box>
      <ErrorNotice error={createCase.error} />

      <Typography variant="h2" sx={{ mt: 4, mb: 1, fontSize: '1.125rem', fontWeight: 700 }}>
        Transactions (masked)
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        {selected.length > 0
          ? `Showing ${frame.length} of ${transactions.length} transactions for ${selected.join(', ')}.`
          : `Showing all ${frame.length} transactions. Select an account to see only its transactions.`}
      </Typography>
      <TableContainer component={Paper} variant="outlined">
        <Table size="small" aria-label="Masked transactions">
          <TableHead>
            <TableRow>
              <TableCell>Transaction</TableCell>
              <TableCell>Account</TableCell>
              <TableCell>Date</TableCell>
              <TableCell>Counterparty</TableCell>
              <TableCell align="right">Amount (USD)</TableCell>
              <TableCell>Memo</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {frame.map((t) => (
              <TableRow key={t.txn_id}>
                <TableCell>{t.txn_id}</TableCell>
                <TableCell>{t.account_id}</TableCell>
                <TableCell>{t.date}</TableCell>
                <TableCell>{t.counterparty}</TableCell>
                <TableCell align="right">{formatUsd(t.amount_usd)}</TableCell>
                <TableCell>{t.memo ?? ''}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      {selected.length === 1 && screeningFor(screening, selected[0]).length > 0 && (
        <Typography variant="body2" sx={{ mt: 2 }}>
          Sanctions or PEP hits for {selected[0]}: {screeningFor(screening, selected[0]).length}
        </Typography>
      )}
    </Box>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="h3" sx={{ fontWeight: 700, color: tokens.navy }}>
        {value}
      </Typography>
    </Paper>
  );
}

function SeverityText({ severity }: { severity: string }) {
  // The word carries the meaning; colour is only an emphasis.
  return <Typography component="span" sx={{ fontWeight: severity === 'high' ? 700 : 400 }}>{nice(severity)}</Typography>;
}

function MultiFilter({
  label,
  options,
  value,
  onChange,
  format = (v: string) => v,
}: {
  label: string;
  options: string[];
  value: string[];
  onChange: (next: string[]) => void;
  format?: (v: string) => string;
}) {
  const id = `filter-${label.replace(/\s+/g, '-').toLowerCase()}`;
  return (
    <FormControl size="small">
      <InputLabel id={`${id}-label`}>{label}</InputLabel>
      <Select
        multiple
        labelId={`${id}-label`}
        value={value}
        onChange={(event) => {
          const next = event.target.value;
          onChange(typeof next === 'string' ? next.split(',') : next);
        }}
        input={<OutlinedInput label={label} />}
        renderValue={(selected) => selected.map(format).join(', ')}
      >
        {options.map((option) => (
          <MenuItem key={option} value={option}>
            {format(option)}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
}
