import { Compass } from 'lucide-react';
import { Link } from 'react-router-dom';

import EmptyState from '../components/EmptyState';

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-xl py-10">
      <EmptyState
        icon={Compass}
        title="Page not found"
        description="This route does not exist in MediaFetch. Head back to the downloader to paste a URL."
        action={
          <Link to="/" className="btn-primary">
            Back to the downloader
          </Link>
        }
      />
    </div>
  );
}

export default NotFoundPage;
