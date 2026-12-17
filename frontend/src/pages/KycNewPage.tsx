import {
  Alert,
  Box,
  Button,
  Checkbox,
  FormControlLabel,
  MenuItem,
  Paper,
  TextField,
  Typography,
} from '@mui/material';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState, type ChangeEvent, type FormEvent } from 'react';
import { ApiError } from '../api/client';
import {
  kycApplications,
  type KycApplicationCreate,
  type KycApplicationResult,
} from '../api/kycApplications';
import { ErrorNotice, StatusChip } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';

const MAX_PHOTO_BYTES = 2 * 1024 * 1024;

interface FormState {
  full_name: string;
  aliases: string;
  address: string;
  country: string;
  mobile: string;
  document_type: string;
  issuing_country: string;
  document_expiry: string;
  kyc_status: string;
  product: string;
  channel: string;
  pep_declared: boolean;
}

const EMPTY: FormState = {
  full_name: '',
  aliases: '',
  address: '',
  country: '',
  mobile: '',
  document_type: 'passport',
  issuing_country: '',
  document_expiry: '',
  kyc_status: 'pending',
  product: 'current_account',
  channel: 'branch',
  pep_declared: false,
};

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === 'string' ? reader.result : '';
      resolve(text.slice(text.indexOf(',') + 1));
    };
    reader.onerror = () => reject(new Error('read failed'));
    reader.readAsDataURL(file);
  });
}

function ratingTone(rating: string | null): 'danger' | 'warn' | 'ok' | 'neutral' {
  if (rating === 'high') return 'danger';
  if (rating === 'medium') return 'warn';
  if (rating === 'low') return 'ok';
  return 'neutral';
}

export function KycNewPage() {
  usePageTitle(SCREENS.kycNew.title);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [photo, setPhoto] = useState<File | null>(null);
  const [photoError, setPhotoError] = useState<string | null>(null);
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});

  const meta = useQuery({ queryKey: ['kyc', 'meta'], queryFn: kycApplications.meta, staleTime: Infinity });
  const submit = useMutation<KycApplicationResult, unknown, KycApplicationCreate>({
    mutationFn: kycApplications.create,
  });

  const serverErrors: Record<string, string> = {};
  if (submit.error instanceof ApiError) {
    for (const item of submit.error.fieldErrors) serverErrors[item.field] = item.reason;
  }
  const fieldError = (name: string): string | undefined => clientErrors[name] ?? serverErrors[name];
  const unplacedError = submit.error instanceof ApiError && submit.error.fieldErrors.length > 0 ? null : submit.error;

  const set =
    (name: keyof FormState) =>
    (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>): void => {
      setForm((current) => ({ ...current, [name]: event.target.value }));
    };

  const onPhoto = (event: ChangeEvent<HTMLInputElement>): void => {
    const file = event.target.files?.[0] ?? null;
    setPhotoError(null);
    if (file !== null && file.size > MAX_PHOTO_BYTES) {
      setPhoto(null);
      setPhotoError('The photo is larger than 2 MB.');
      return;
    }
    setPhoto(file);
  };

  const onSubmit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    const problems: Record<string, string> = {};
    if (form.full_name.trim().length < 2) problems.full_name = 'Enter the customer name.';
    setClientErrors(problems);
    if (Object.keys(problems).length > 0) return;

    const aliases = form.aliases
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
    const body: KycApplicationCreate = {
      full_name: form.full_name,
      aliases,
      address: form.address,
      country: form.country,
      mobile: form.mobile,
      document_type: form.document_type,
      issuing_country: form.issuing_country,
      document_expiry: form.document_expiry,
      kyc_status: form.kyc_status,
      product: form.product,
      channel: form.channel,
      pep_declared: form.pep_declared,
    };
    if (photo !== null) body.photo_base64 = await toBase64(photo);
    submit.mutate(body);
  };

  const result = submit.data;
  const countries = meta.data?.countries ?? [];

  return (
    <Box component="section" aria-labelledby="page-title">
      <Typography variant="h1" id="page-title">
        {SCREENS.kycNew.title}
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
        Each detail is screened on its own. A result is a lead for a Compliance Officer; nothing is cleared,
        rejected or frozen automatically. There is no field for an ID number: document checks come from the
        vendor as an attestation.
      </Typography>

      <ErrorNotice error={meta.error} />
      <ErrorNotice error={unplacedError} />

      <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
        <Box component="form" onSubmit={onSubmit} noValidate aria-label="New customer screening">
          <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))' }}>
            <TextField
              label="Full name"
              required
              value={form.full_name}
              onChange={set('full_name')}
              error={fieldError('full_name') !== undefined}
              helperText={fieldError('full_name')}
              slotProps={{ htmlInput: { maxLength: 100 } }}
            />
            <TextField
              label="Aliases (one per line)"
              multiline
              minRows={2}
              value={form.aliases}
              onChange={set('aliases')}
              error={fieldError('aliases') !== undefined}
              helperText={fieldError('aliases')}
            />
            <TextField
              label="Address"
              value={form.address}
              onChange={set('address')}
              error={fieldError('address') !== undefined}
              helperText={fieldError('address')}
              slotProps={{ htmlInput: { maxLength: 200 } }}
            />
            <TextField
              select
              label="Country"
              value={form.country}
              onChange={set('country')}
              error={fieldError('country') !== undefined}
              helperText={fieldError('country')}
            >
              <MenuItem value="">Not given</MenuItem>
              {countries.map((country) => (
                <MenuItem key={country.code} value={country.code}>
                  {country.name}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label="Mobile (+country code)"
              value={form.mobile}
              onChange={set('mobile')}
              error={fieldError('mobile') !== undefined}
              helperText={fieldError('mobile') ?? 'Stored masked; only the last four digits are kept.'}
            />
            <TextField
              select
              label="Document type"
              value={form.document_type}
              onChange={set('document_type')}
              error={fieldError('document_type') !== undefined}
              helperText={fieldError('document_type')}
            >
              {(meta.data?.document_types ?? [form.document_type]).map((value) => (
                <MenuItem key={value} value={value}>
                  {nice(value)}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              label="Issuing country"
              value={form.issuing_country}
              onChange={set('issuing_country')}
              error={fieldError('issuing_country') !== undefined}
              helperText={fieldError('issuing_country')}
            >
              <MenuItem value="">Not given</MenuItem>
              {countries.map((country) => (
                <MenuItem key={country.code} value={country.code}>
                  {country.name}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label="Document expiry"
              type="date"
              value={form.document_expiry}
              onChange={set('document_expiry')}
              error={fieldError('document_expiry') !== undefined}
              helperText={fieldError('document_expiry')}
              slotProps={{ inputLabel: { shrink: true } }}
            />
            <TextField
              select
              label="KYC status"
              value={form.kyc_status}
              onChange={set('kyc_status')}
              error={fieldError('kyc_status') !== undefined}
              helperText={fieldError('kyc_status')}
            >
              {(meta.data?.kyc_statuses ?? [form.kyc_status]).map((value) => (
                <MenuItem key={value} value={value}>
                  {nice(value)}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              label="Product"
              value={form.product}
              onChange={set('product')}
              error={fieldError('product') !== undefined}
              helperText={fieldError('product')}
            >
              {(meta.data?.products ?? [form.product]).map((value) => (
                <MenuItem key={value} value={value}>
                  {nice(value)}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              label="Channel"
              value={form.channel}
              onChange={set('channel')}
              error={fieldError('channel') !== undefined}
              helperText={fieldError('channel')}
            >
              {(meta.data?.channels ?? [form.channel]).map((value) => (
                <MenuItem key={value} value={value}>
                  {nice(value)}
                </MenuItem>
              ))}
            </TextField>
          </Box>

          <FormControlLabel
            sx={{ mt: 1 }}
            control={
              <Checkbox
                checked={form.pep_declared}
                onChange={(event) => setForm((current) => ({ ...current, pep_declared: event.target.checked }))}
              />
            }
            label="Customer declares a politically exposed person (PEP) connection"
          />

          <Box sx={{ mt: 1 }}>
            <Button component="label" variant="outlined" size="small">
              Choose photo (optional)
              <input type="file" hidden accept="image/png,image/jpeg" onChange={onPhoto} aria-label="Customer photo" />
            </Button>
            <Typography component="span" sx={{ ml: 1 }} color="text.secondary">
              {photo ? photo.name : 'No photo chosen'}
            </Typography>
            {(photoError ?? fieldError('photo')) && (
              <Typography color="error" variant="body2" role="alert">
                {photoError ?? fieldError('photo')}
              </Typography>
            )}
            <Typography variant="body2" color="text.secondary">
              Face matching is a triage signal for a person to review. Its threshold is not yet calibrated
              {meta.data?.face_threshold_calibrated === false ? ' (flagged by the server)' : ''}.
            </Typography>
          </Box>

          <Button type="submit" variant="contained" sx={{ mt: 2 }} disabled={submit.isPending}>
            {submit.isPending ? 'Screening...' : 'Screen customer'}
          </Button>
        </Box>
      </Paper>

      {result && <ScreeningResult result={result} />}
    </Box>
  );
}

function ScreeningResult({ result }: { result: KycApplicationResult }) {
  const attributes = result.screening.attributes ?? [];
  return (
    <Paper variant="outlined" sx={{ p: 2 }} component="section" aria-label="Screening result">
      <Typography variant="h2" sx={{ fontSize: '1.25rem', mb: 1 }}>
        Screening result
      </Typography>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
        <StatusChip label={result.alert ? 'Alert' : 'No alert'} tone={result.alert ? 'danger' : 'ok'} />
        <StatusChip label={`Risk: ${nice(result.risk_rating ?? 'not rated')}`} tone={ratingTone(result.risk_rating)} />
        {result.alternate_identity && <StatusChip label="Possible alternate identity" tone="warn" />}
        <StatusChip label={nice(result.status)} tone="neutral" />
      </Box>
      <Alert severity="info" sx={{ mb: 2 }}>
        A Compliance Officer decides. High-risk customers need a second officer to confirm a clear.
      </Alert>
      <Box component="ul" sx={{ pl: 3, m: 0 }} aria-label="Attribute results">
        {attributes.map((attribute) => (
          <li key={attribute.attribute}>
            <strong>{nice(attribute.attribute)}</strong>: {nice(attribute.status)}
            {attribute.matches.length > 0 &&
              ` (${attribute.matches.map((m) => `${m.list_name ?? m.entity_id} ${Math.round((m.score ?? 0) * 100)}%`).join(', ')})`}
            {attribute.note ? ` - ${attribute.note}` : ''}
          </li>
        ))}
      </Box>
      {result.rating && (
        <Box sx={{ mt: 2 }}>
          <Typography variant="subtitle2">Risk factors (score {result.rating.score})</Typography>
          <Box component="ul" sx={{ pl: 3, m: 0 }} aria-label="Risk factors">
            {result.rating.factors.map((factor) => (
              <li key={`${factor.factor}-${factor.value}`}>
                {nice(factor.factor)}: {nice(factor.value)} ({factor.points} points)
              </li>
            ))}
          </Box>
        </Box>
      )}
      <Typography sx={{ mt: 2 }}>
        <Link to="/kyc">Back to KYC records</Link>
      </Typography>
    </Paper>
  );
}
