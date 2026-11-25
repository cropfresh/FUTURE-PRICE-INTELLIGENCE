import "./globals.css";

export const metadata = {
  title: "CropFresh — Future Price Intelligence",
  description: "Mandi prices, forecasts, futures and model accuracy",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <div className="topbar-inner">
            <a href="/" className="brand">CropFresh <span>FPI</span></a>
            <nav className="nav">
              <a href="/">Prices</a>
              <a href="/crop-view">Crop view</a>
              <a href="/best-price">Best price</a>
              <a href="/forecast">Forecast</a>
              <a href="/futures">Futures</a>
              <a href="/accuracy">Accuracy</a>
            </nav>
          </div>
        </header>
        <main className="main">{children}</main>
        <footer className="footer">
          Reported prices are as reported on the stated arrival date — not live or intraday values.
        </footer>
      </body>
    </html>
  );
}
