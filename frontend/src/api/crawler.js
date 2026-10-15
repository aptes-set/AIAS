import request from '@/utils/request'

export function listCrawlTasks(params) {
  return request.get('/crawler/tasks', { params })
}

export function getCrawlTask(id) {
  return request.get(`/crawler/tasks/${id}`)
}

export function listCrawlFindings(id, type) {
  return request.get(`/crawler/tasks/${id}/findings`, { params: { type } })
}

export function listCrawlPages(id) {
  return request.get(`/crawler/tasks/${id}/pages`)
}

export function deleteCrawlTask(id) {
  return request.delete(`/crawler/tasks/${id}`)
}
