import { Alert, Box, Button, MenuItem, Paper, TextField, Typography } from '@mui/material';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState, type ChangeEvent, type FormEvent } from 'react';
import { ApiError } from '../api/client';
import {
  kycApplications,
  type KycAttribute,
  type KycFields,
  type KycScreenResult,
} from '../api/kycApplications';
import { ErrorNotice, StatusChip } from '../components/Notice';
import { usePageTitle } from '../components/usePageTitle';
import {
  checkPhotoFile,
  checkPhotoSize,
  documentLabel,
  precheckOnboarding,
  readImageSize,
} from '../features/kycPrecheck';
import { PhotoComparison, PhotoPreview } from '../features/PhotoComparison';
import { nice } from '../lib/format';
import { SCREENS } from '../routes/screens';

const EMPTY: KycFields = {
  full_name: '',
  mobile: '',
  address: '',
  country: '',
  document_type: 'passport',
  issuing_country: '',
  document_expiry: '',
  kyc_status: 'pending',
  id_verification: 'not_checked',
};

const EXPIRY_HELP: Record<string, string> = {
  none: 'This document has no expiry date.',
  required_future: 'Required: a date after today.',
  recent_3m: 'Enter the bill date (within the last 3 months).',
  optional: 'Optional.',
};

function statusTone(attribute: KycAttribute): 'danger' | 'warn' | 'ok' | 'neutral' {
  if (attribute.triggers_alert) return 'danger';
  if (attribute.status === 'clear') return 'ok';
  if (attribute.status === 'not_screened') return 'neutral';
  return 'warn';
}

export function KycNewPage() {
  usePageTitle(SCREENS.kycNew.title);
  const [form, setForm] = useState<KycFields>(EMPTY);
  const [photo, setPhoto] = useState<File | null>(null);
  const [photoKey, setPhotoKey] = useState(0); // new key resets the file input on Remove
  const [photoError, setPhotoError] = useState<string | null>(null);
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});

  const meta = useQuery({ queryKey: ['onboarding', 'meta'], queryFn: kycApplications.meta, staleTime: Infinity });
  const submit = useMutation<KycScreenResult, unknown, { fields: KycFields; photo: File | null }>({
    mutationFn: ({ fields, photo: file }) => kycApplications.screen(fields, file),
  });

  const serverErrors: Record<string, string> = {};
  if (submit.error instanceof ApiError) {
    for (const item of submit.error.fieldErrors) serverErrors[item.field] = item.reason;
  }
  const fieldError = (name: string): string | undefined => clientErrors[name] ?? serverErrors[name];
  const placed = submit.error instanceof ApiError && submit.error.fieldErrors.length > 0;

  const rule = meta.data?.doc_rules[form.document_type];
  const countries = meta.data?.countries ?? [];

  const set =
    (name: keyof KycFields) =>
    (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>): void => {
      setForm((current) => ({ ...current, [name]: event.target.value }));
      setClientErrors((current) => {
        const next = { ...current };
        delete next[name];
        return next;
      });
    };

  const onDocumentType = (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>): void => {
    const next = meta.data?.doc_rules[event.target.value];
    setForm((current) => ({
      ...current,
      document_type: event.target.value,
      // A fixed issuing country follows the document; no expiry applies to a document that has none.
      issuing_country:
        next !== undefined && next.issuing_country.length === 2 ? next.issuing_country : current.issuing_country,
      document_expiry: next?.expiry === 'none' ? '' : current.document_expiry,
    }));
    setClientErrors({});
  };

  const onPhoto = async (event: ChangeEvent<HTMLInputElement>): Promise<void> => {
    const file = event.target.files?.[0] ?? null;
    setPhoto(null);
    setPhotoError(null);
    if (file === null) return;
    const fileProblem = checkPhotoFile(file);
    if (fileProblem !== '') {
      setPhotoError(fileProblem);
      return;
    }
    const size = await readImageSize(file);
    const sizeProblem = size === null ? '' : checkPhotoSize(size.width, size.height);
    if (sizeProblem !== '') {
      setPhotoError(sizeProblem);
      return;
    }
    setPhoto(file);
  };

  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    const problems = precheckOnboarding(form, rule);
    setClientErrors(problems);
    if (Object.keys(problems).length > 0 || photoError !== null) return;
    submit.mutate({ fields: form, photo });
  };

  const result = submit.data;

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
      <ErrorNotice error={placed ? null : submit.error} />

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
              helperText={fieldError('country') ?? (meta.isPending ? 'Loading countries...' : undefined)}
            >
              <MenuItem value="">Not given</MenuItem>
              {countries.map((country) => (
                <MenuItem key={country.code} value={country.code}>
                  {country.name} ({country.code})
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
              onChange={onDocumentType}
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
              helperText={
                fieldError('issuing_country') ??
                (rule?.issuing_country === 'required'
                  ? `Required for a ${documentLabel(form.document_type)}.`
                  : undefined)
              }
            >
              <MenuItem value="">Not given</MenuItem>
              {countries.map((country) => (
                <MenuItem key={country.code} value={country.code}>
                  {country.name} ({country.code})
                </MenuItem>
              ))}
            </TextField>
            <TextField
              label={rule?.expiry === 'recent_3m' ? 'Bill date' : 'Document expiry'}
              type="date"
              value={form.document_expiry}
              onChange={set('document_expiry')}
              disabled={rule?.expiry === 'none'}
              error={fieldError('document_expiry') !== undefined}
              helperText={fieldError('document_expiry') ?? EXPIRY_HELP[rule?.expiry ?? 'optional']}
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
              label="ID verification (attestation)"
              value={form.id_verification}
              onChange={set('id_verification')}
              error={fieldError('id_verification') !== undefined}
              helperText={fieldError('id_verification') ?? 'Whether the document was checked outside this system.'}
            >
              {(meta.data?.id_verification ?? [form.id_verification]).map((value) => (
                <MenuItem key={value} value={value}>
                  {nice(value)}
                </MenuItem>
              ))}
            </TextField>
          </Box>

          <Box sx={{ mt: 2 }}>
            <Button component="label" variant="outlined" size="small">
              Choose photo (optional)
              <input
                type="file"
                hidden
                key={photoKey}
                accept="image/png,image/jpeg"
                onChange={(event) => void onPhoto(event)}
                aria-label="Customer photo"
              />
            </Button>
            <Typography component="span" sx={{ ml: 1 }} color="text.secondary">
              {photo ? photo.name : 'No photo chosen'}
            </Typography>
            {(photoError ?? fieldError('photo')) && (
              <Typography color="error" variant="body2" role="alert">
                {photoError ?? fieldError('photo')}
              </Typography>
            )}
            {photo && (
              <PhotoPreview
                file={photo}
                onRemove={() => {
                  setPhoto(null);
                  setPhotoKey((key) => key + 1);
                }}
              />
            )}
            <Typography variant="body2" color="text.secondary">
              Face matching is a triage signal for a person to review. Its threshold is not yet calibrated.
            </Typography>
          </Box>

          <Button type="submit" variant="contained" sx={{ mt: 2 }} disabled={submit.isPending}>
            {submit.isPending ? 'Screening...' : 'Screen customer'}
          </Button>
        </Box>
      </Paper>

      {result && <ScreeningResult result={result} photoSent={photo !== null} photo={photo} />}
    </Box>
  );
}

function matchText(match: KycAttribute['matches'][number]): string {
  const label = match.name ?? match.entity_id ?? 'match';
  const score = typeof match.score === 'number' ? ` ${Math.round(match.score * 100)}%` : '';
  const type = match.match_type ? `, ${nice(match.match_type)}` : '';
  const signals = Array.isArray(match.signals) && match.signals.length > 0 ? ` [${match.signals.join(', ')}]` : '';
  return `${label}${score}${type}${signals}`;
}

function ScreeningResult({
  result,
  photoSent,
  photo,
}: {
  result: KycScreenResult;
  photoSent: boolean;
  photo: File | null;
}) {
  const { attributes, notes, alert } = result.result;
  const image = attributes.find((attribute) => attribute.attribute === 'image');
  const imageOff = photoSent && (image === undefined || image.status === 'not_screened');
  return (
    <Paper variant="outlined" sx={{ p: 2 }} component="section" aria-label="Screening result">
      <Typography variant="h2" sx={{ fontSize: '1.25rem', mb: 1 }}>
        Screening result
      </Typography>
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2 }}>
        <StatusChip label={alert ? 'Alert' : 'No alert'} tone={alert ? 'danger' : 'ok'} />
      </Box>
      <Alert severity="info" sx={{ mb: 2 }}>
        A Compliance Officer decides. Nothing was cleared, rejected or frozen.
      </Alert>
      {imageOff && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          The photo passed the quality checks but was not face-screened: image screening is turned off on this
          server.
        </Alert>
      )}
      <Box component="ul" sx={{ pl: 3, m: 0 }} aria-label="Attribute results">
        {attributes.map((attribute) => (
          <li key={attribute.attribute}>
            <strong>{nice(attribute.attribute)}</strong>{' '}
            <StatusChip label={nice(attribute.status)} tone={statusTone(attribute)} />
            {attribute.matches.length > 0 && <> {attribute.matches.map(matchText).join('; ')}</>}
            {attribute.note ? ` - ${attribute.note}` : ''}
          </li>
        ))}
      </Box>
      <PhotoComparison image={image} photo={photo} />
      {notes.length > 0 && (
        <Box component="ul" sx={{ pl: 3, mt: 1, mb: 0 }} aria-label="Notes">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </Box>
      )}
      <Typography sx={{ mt: 2 }}>
        <Link to="/kyc">Back to KYC records</Link>
      </Typography>
    </Paper>
  );
}
