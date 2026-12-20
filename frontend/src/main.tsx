import React from 'react'
import ReactDOM from 'react-dom/client'
import { ConfigProvider } from 'antd'
import ruRU from 'antd/locale/ru_RU'
import dayjs from 'dayjs'
import 'dayjs/locale/ru'
import { Provider } from 'react-redux'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import App from './app/App'
import { store } from './redux/store'
import './styles/global.css'

dayjs.locale('ru')
const router = createBrowserRouter([{ path: '*', element: <App /> }])
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Provider store={store}>
      <ConfigProvider
        locale={ruRU}
        theme={{
          token: {
            colorPrimary: '#1677ff',
            colorLink: '#1677ff',
            colorText: '#222',
            colorBorderSecondary: '#d9d9d9',
            borderRadius: 2,
            borderRadiusLG: 8,
            fontFamily: 'Inter, Arial, sans-serif',
            fontSize: 14,
            controlHeight: 40,
          },
          components: {
            Button: { controlHeight: 32, paddingInline: 16 },
            Tag: { borderRadiusSM: 2 },
            Card: { headerFontSize: 16, bodyPadding: 16 },
          },
        }}
      >
        <RouterProvider router={router} />
      </ConfigProvider>
    </Provider>
  </React.StrictMode>,
)
