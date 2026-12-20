import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command, mode }) => {
  // Без адреса API сборка молча стала бы демонстрацией. Демо включается только явной пустой строкой.
  if (command === 'build' && loadEnv(mode, '.', 'VITE_').VITE_API_URL === undefined)
    throw new Error('Задайте VITE_API_URL (пустое значение включает демонстрацию)')

  return {
    plugins: [react()],
    // Сервер разрешает запросы только с этого порта, поэтому не переезжаем на соседний.
    server: { port: 5173, strictPort: true },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            framework: ['react', 'react-dom/client', 'react-router-dom', '@reduxjs/toolkit', 'react-redux'],
            transport: ['axios'],
          },
        },
      },
    },
  }
})
