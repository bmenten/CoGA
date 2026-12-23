import React from 'react';
import { Navigate, Outlet, useLocation } from 'react-router';
import { isAuthenticated, signInPath } from '../lib/auth';
import { hasUnsavedWork } from '../lib/unsavedWork';

const RequireAuth: React.FC = () => {
  const location = useLocation();
  // A page kept for its unsaved work after its session expired stays when its address changes.
  if (isAuthenticated() || hasUnsavedWork()) {
    return <Outlet />;
  }

  return <Navigate to={signInPath(`${location.pathname}${location.search}${location.hash}`)} replace />;
};

export default RequireAuth;
