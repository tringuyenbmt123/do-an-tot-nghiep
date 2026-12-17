import client from './client'

export const getDDoSSummary = () => client.get('/api/v1/ddos/summary')

