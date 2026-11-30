import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App } from './app'
import './styles.css'
const client = new QueryClient({defaultOptions:{queries:{staleTime:20_000, retry:false, refetchOnWindowFocus:false}}})
createRoot(document.getElementById('root')!).render(<QueryClientProvider client={client}><BrowserRouter><App/></BrowserRouter></QueryClientProvider>)

