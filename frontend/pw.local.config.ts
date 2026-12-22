import base from './playwright.config';
export default { ...base, reporter: 'list', use: { ...base.use, launchOptions: { executablePath: process.env.PW_EXE } } };
