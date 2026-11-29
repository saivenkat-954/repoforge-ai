package main

import "github.com/gin-gonic/gin"

type ItemStore interface {
	Count() int
}

type Server struct {
	store ItemStore
}

func (s *Server) Register(r *gin.Engine) {
	// TODO: add structured request logging
	r.GET("/items", func(c *gin.Context) {
		c.JSON(200, gin.H{"count": s.store.Count()})
	})
}
