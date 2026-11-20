export default function StaleBadge({ stale }) {
  if (stale) {
    return (
      <span className="badge stale" title="The last forecast job failed — these values may be out of date">
        stale
      </span>
    );
  }
  return <span className="badge ok">fresh</span>;
}
