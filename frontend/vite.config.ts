import {defineConfig} from 'vite';
import {env} from 'node:process';
import tailwind from '@tailwindcss/vite';
const port = env.AI_EVAL_API_PORT ?? '8000';
if (!/^\d{1,5}$/.test(port) || +port < 1 || +port > 65535) throw new Error('Invalid AI_EVAL_API_PORT');
// Preserve the UI Host so origin-bound browser sessions also work through Vite.
export default defineConfig({plugins:[tailwind()],server:{host:'127.0.0.1',proxy:{'/api':{target:`http://127.0.0.1:${port}`,changeOrigin:false}}}});
