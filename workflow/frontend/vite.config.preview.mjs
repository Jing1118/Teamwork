// 临时配置：把界面打包成单文件（用于重新生成 界面预览.html，不影响正常 dev/build）
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { viteSingleFile } from 'vite-plugin-singlefile'

export default defineConfig({
  plugins: [vue(), viteSingleFile()],
  build: { outDir: 'dist-preview', emptyOutDir: true }
})
