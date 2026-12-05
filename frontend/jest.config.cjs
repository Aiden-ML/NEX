const nextJest = require('next/jest');

const createJestConfig = nextJest({
  dir: './',
});

const customJestConfig = {
  setupFilesAfterEnv: ['<rootDir>/jest.setup.cjs'],
  roots: ['<rootDir>/tests'],
  testMatch: ['**/*.test.ts', '**/*.test.tsx'],
  moduleNameMapper: {
    '^@/(.*)$': '<rootDir>/$1',
  },
  testEnvironment: 'jest-environment-jsdom',
  // FullCalendar offers CommonJS; jsdom must resolve its Preact dependency using the same condition.
  testEnvironmentOptions: { customExportConditions: ['node', 'node-addons'] },
};

module.exports = createJestConfig(customJestConfig);
