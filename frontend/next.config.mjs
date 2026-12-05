import bundleAnalyzer from '@next/bundle-analyzer';

const withBundleAnalyzer = bundleAnalyzer({
  enabled: process.env.ANALYZE === 'true',
});

export default withBundleAnalyzer({
  reactStrictMode: false,
  devIndicators: false,
  headers() {
    return [
      {
        source: '/:path*',
        // The login robot and optional Taskboard are embedded by the NEX origin.
        headers: [{ key: 'X-Frame-Options', value: 'SAMEORIGIN' }],
      },
      {
        source: '/brand/sign-in-robot.html',
        headers: [
          { key: 'Content-Security-Policy', value: 'sandbox allow-scripts' },
          { key: 'Referrer-Policy', value: 'no-referrer' },
        ],
      },
    ];
  },
});
