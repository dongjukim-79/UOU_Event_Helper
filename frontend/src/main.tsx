import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import App from './App'
import './styles.css'

// 학교 서체(윤고딕)는 저장소에 넣지 않고 백엔드가 각자 PC의 서체 폴더에서 내준다.
// 서체가 없으면 빈 CSS가 와서 대체 서체(Pretendard 등)로 그려진다.
// index.html에 직접 쓰면 Vite 빌드가 /api 경로를 자산으로 찾으려 해서 여기서 붙인다.
const brandFonts = document.createElement('link')
brandFonts.rel = 'stylesheet'
brandFonts.href = '/api/brand/fonts.css'
document.head.appendChild(brandFonts)

// 백엔드가 빌드 결과를 정적 파일로 주므로, 서버 쪽 경로 설정이 필요 없는 해시 라우터를 쓴다.
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <HashRouter>
      <App />
    </HashRouter>
  </StrictMode>,
)
