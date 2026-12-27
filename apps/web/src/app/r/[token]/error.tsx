"use client";

export default function PayPageError({ reset }: { reset: () => void }) {
  return (
    <main className="pay-page">
      <section role="alert">
        <h1>We cannot check this order right now</h1>
        <p>To be safe, no payment is possible at the moment. Please try again in a few minutes.</p>
        <button type="button" onClick={reset}>Try again</button>
      </section>
    </main>
  );
}
