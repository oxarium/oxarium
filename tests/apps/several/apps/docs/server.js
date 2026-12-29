const { createServer } = require('node:http');
const { version } = require('@several/words');

createServer((_, answer) => answer.end(JSON.stringify({ app: 'docs', version }))).listen(process.env.PORT);
