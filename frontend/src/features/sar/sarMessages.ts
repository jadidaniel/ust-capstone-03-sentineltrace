// Plain-language text for the rule codes the SAR API returns. The API sends codes and
// counts only, never the offending value (NFR-07), so these messages never show one.
import { ApiError } from '../../api/client';

const FAILURE_TITLE: Record<string, string> = {
  grounding_failed: 'The draft cited facts that are not in the ledger',
  incomplete_sections: 'The draft is missing sections',
  guardrail_blocked: 'A safety guardrail blocked the draft',
  provider_unavailable: 'No model provider answered',
  no_findings: 'This case has no verified findings to draft from',
  worker_lost: 'The drafting worker stopped responding',
  internal_error: 'Drafting failed',
};

const FAILURE_ADVICE: Record<string, string> = {
  grounding_failed:
    'Every transaction ID, amount and date in a draft must exist in the ledger. Nothing was saved.',
  incomplete_sections:
    'The model was asked once more and still left out a section. Nothing was saved as a draft.',
  guardrail_blocked: 'The request or the reply broke a safety rule. Nothing was saved.',
  provider_unavailable: 'Both the primary model and the fallback model failed. Try again in a few minutes.',
  no_findings: 'Run detection on the account first, or choose a case with findings.',
  worker_lost: 'The job was not finished. It is safe to start it again.',
  internal_error: 'Nothing was saved. Try again, and report it if it keeps happening.',
};

export function failureTitle(code: string): string {
  return FAILURE_TITLE[code] ?? 'Drafting failed';
}

export function failureAdvice(code: string): string {
  return FAILURE_ADVICE[code] ?? 'Nothing was saved. Try again.';
}

const RULE_TEXT: Record<string, string> = {
  unknown_txn_id: 'A transaction ID in the text is not in the ledger.',
  ungrounded_amount: 'An amount in the text is not in the ledger.',
  ungrounded_timestamp: 'A date or time in the text is not in the ledger.',
  no_citations: 'The text cites no transaction ID.',
  missing_sections: 'The text is missing one of the five parts (Who, What, When, Where, Why).',
  section_missing: 'This part is missing.',
  four_eyes: 'You wrote a version of this draft, so another officer must approve it.',
  not_listed_officer: 'Only a listed Compliance Officer can do this.',
  approval_required: 'An officer must approve the current version first.',
  case_not_assigned: 'This case is not assigned to you.',
  role_not_allowed: 'Your role does not allow this action.',
  already_filed: 'This draft is already recorded as filed.',
  already_decided: 'The current version already has a decision. Edit it to start a new review.',
  no_change: 'The text is the same as the current version.',
  legal_hold: 'A legal hold blocks this.',
  retention_period: 'The retention period has not ended.',
};

function ruleText(codePair: string): string {
  const [field, reason = ''] = codePair.split(':');
  if (reason.startsWith('guardrail_')) {
    return `Guardrail ${reason.slice('guardrail_'.length).toUpperCase()} refused this text.`;
  }
  const text = RULE_TEXT[reason];
  if (!text) return 'The request was refused.';
  return field.startsWith('missing.') ? `${field.slice('missing.'.length)}: ${text}` : text;
}

/** A sentence for a failed SAR call. Uses only the status and the API's rule codes. */
export function sarErrorText(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Something went wrong. Try again.';
  if (error.status === 0) return 'The API could not be reached.';
  if (error.status === 401) return 'Your session has ended. Sign in again.';
  if (error.status === 412) return 'Someone else changed this draft. Reload it and apply your edit again.';
  if (error.status === 428) return 'The draft version was not sent. Reload the draft.';
  if (error.status === 410) return 'This draft was erased.';
  if (error.status === 404) return 'This draft does not exist or is not visible to you.';
  const codes = (error.detail ?? '').split(';').map((part) => part.trim()).filter(Boolean);
  if (codes.length > 0) return codes.map(ruleText).join(' ');
  if (error.status === 403) return 'Your role does not allow this action.';
  return `Request failed (${error.status}).`;
}
