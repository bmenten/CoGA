import React from 'react';

/** Why the sign-out did not go through, in the gate's dialog it was made from. */
const SignOutFailure: React.FC<{ error: string | null }> = ({ error }) =>
  error ? (
    <p className="report-signed-warning" role="alert">
      <strong>Not signed out.</strong> {error}
    </p>
  ) : null;

export default SignOutFailure;
