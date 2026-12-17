import js from '@eslint/js';
import react from 'eslint-plugin-react';
import tseslint from 'typescript-eslint';

// Model text is rendered as plain text (TECH_SPEC 8.2). These rules keep raw
// HTML injection out of the codebase: react/no-danger covers the JSX prop,
// the restricted syntax covers direct DOM writes.
export default tseslint.config(
  { ignores: ['dist', 'coverage'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx,js}'],
    plugins: { react },
    settings: { react: { version: '18.3' } },
    rules: {
      'react/no-danger': 'error',
      'no-restricted-syntax': [
        'error',
        {
          selector: 'MemberExpression[property.name=/^(innerHTML|outerHTML)$/]',
          message: 'Do not write raw HTML. Render text as React children (TECH_SPEC 8.2).',
        },
        {
          selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
          message: 'Do not write raw HTML. Render text as React children (TECH_SPEC 8.2).',
        },
      ],
    },
  },
);
